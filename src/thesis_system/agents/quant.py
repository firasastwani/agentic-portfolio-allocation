"""Host-controlled quant coordinator; no model output can bypass saved-tool gates."""

import hashlib
from datetime import date
from itertools import combinations
from typing import Literal

from langgraph.runtime import Runtime

from thesis_system.domain.market import MarketSnapshot, OptionQuote
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import (
    ComparisonCandidate,
    ComparisonInput,
    ComparisonProvenance,
    ComparisonThesis,
    QuantResult,
)
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.quant.construction import ConstructionRequest
from thesis_system.quant.generalization import enqueue_after_use
from thesis_system.quant.registry import entries, plan_specialization, search
from thesis_system.quant.runtime import payload_bytes, run_saved_tool
from thesis_system.quant.versions import producer_commit
from thesis_system.quant.workflow import build_tool
from thesis_system.verticals import vertical_debit, vertical_structure


def quant(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Search before analysis and persist a typed no-recommendation when capability is missing."""
    thesis_id = state["thesis_id"]
    snapshot_id = state.get("market_snapshot_id")
    if state.get("settled_analysis") and snapshot_id:
        store = runtime.context.store
        report = store.get_record("market_validation", snapshot_id, MarketDataValidationReport)
        close = report.settled_close
        if close is None:
            raise ValueError("Missing settled-close reference")
        result = QuantResult(
            id=new_id("quant"),
            thesis_id=thesis_id,
            snapshot_id=snapshot_id,
            status="complete",
            outputs={
                "settled_close": close.model_dump(mode="json"),
                "quote_status": "non_actionable",
                "underlying_sensitivity": [
                    {"assumed_return": shock, "reference_price": close.price * (1 + shock)}
                    for shock in (-0.05, 0.0, 0.05)
                ],
            },
            explanation="Underlying sensitivity at -5%, flat and +5% from the regular close. "
            "No probabilities, contract rankings or executable prices.",
        )
        store.put_record("quant_result", result.id, result)
        return {"quant_result_ids": [result.id]}
    # Every supported thesis ultimately needs a tool that compares no-trade, shares, and eligible
    # option structures. The empty bootstrap library therefore blocks safely rather than allowing
    # a language model to calculate those quantities in prose.
    library = runtime.context.quant_library
    candidates = search("instrument comparison", library_root=library)
    build_blocker = None
    specialization = plan_specialization("instrument comparison", library_root=library)
    if (
        snapshot_id
        and runtime.context.quant_author
        and runtime.context.quant_sandbox
        and specialization.action == "specialize_then_generalize"
    ):
        try:
            build_tool(
                ConstructionRequest(
                    query=(
                        "instrument comparison for supported shares, long options, and debit "
                        "spreads"
                    ),
                    tool_id="instrument_comparison_specialized",
                    tier="specialized",
                ),
                runtime.context.quant_author,
                runtime.context.quant_sandbox,
                runtime.context.store,
                root=library.parent,
            )
        except (OSError, ValueError) as error:
            build_blocker = f"Specialized quant construction blocked ({type(error).__name__})."
        else:
            candidates = search("instrument comparison", library_root=library)
    selected = [
        entry
        for entry in candidates
        if entry.canonical
        and entry.quantity == "instrument_comparison"
        and entry.status != "demoted"
        and (
            entry.tier == "general"
            or entry.foundation_status in {"pending_generalization", "uses_general"}
        )
    ]
    gate_evidence = {
        e.id: digest
        for e in selected
        if (digest := runtime.context.store.promotion_evidence(e.id, e.version, e.content_hash))
    }
    selected = [e for e in selected if e.id in gate_evidence]
    portfolio_id = state.get("portfolio_snapshot_id")
    pipeline = runtime.context.market_data
    if (
        len(selected) == 1
        and snapshot_id
        and portfolio_id
        and pipeline
        and runtime.context.quant_sandbox is not None
    ):
        thesis = runtime.context.store.get_record("thesis", thesis_id, Thesis)
        snapshot = runtime.context.store.get_record("market_snapshot", snapshot_id, MarketSnapshot)
        report = runtime.context.store.get_record(
            "market_validation", snapshot_id, MarketDataValidationReport
        )
        symbols = [option.contract_symbol for option in snapshot.option_chain]
        if (
            snapshot.id != report.snapshot_id
            or snapshot.id != snapshot_id
            or thesis.tickers != [snapshot.ticker]
            or not report.usable_for_pricing
            or len(set(symbols)) != len(symbols)
            or sorted(symbols) != sorted(row.contract_symbol for row in report.contracts)
        ):
            raise ValueError("Snapshot and validation report do not support analysis.")
        eligible = set(report.usable_contract_symbols)
        archive_hash = pipeline.verified_archive_hash(snapshot, report)
        now = runtime.context.review_clock()
        eligible &= pipeline.pricing_symbols(snapshot, now)
        portfolio = runtime.context.store.get_record("portfolio", portfolio_id, PortfolioContext)
        limits = runtime.context.risk.limits
        if portfolio.ticker != snapshot.ticker:
            raise ValueError("Portfolio ticker differs from market snapshot")
        choices = [ComparisonCandidate(structure="no_trade")]
        if thesis.direction == "bullish" and "shares" in limits.allowed_structures:
            choices.append(ComparisonCandidate(structure="shares"))
        chain = []
        tool = selected[0]
        verticals_verified = (
            runtime.context.store.promotion_evidence(
                tool.id, tool.version, tool.content_hash, verticals=True
            )
            == gate_evidence[tool.id]
        )
        pairs: dict[tuple[date, str, int | None], list[OptionQuote]] = {}
        for quote in snapshot.option_chain:
            structure: Literal["long_call", "long_put"] = (
                "long_call" if quote.right == "call" else "long_put"
            )
            single_allowed = structure in limits.allowed_structures
            pair_allowed = (
                verticals_verified and vertical_structure(quote.right) in limits.allowed_structures
            )
            if (
                quote.contract_symbol in eligible
                and (single_allowed or pair_allowed)
                and (thesis.direction, quote.right) in {("bullish", "call"), ("bearish", "put")}
                and quote.multiplier
                and quote.implied_volatility is not None
                and quote.expiry > now.date()
            ):
                if single_allowed:
                    choices.append(
                        ComparisonCandidate(
                            structure=structure, contract_symbol=quote.contract_symbol
                        )
                    )
                if pair_allowed:
                    pairs.setdefault((quote.expiry, quote.right, quote.multiplier), []).append(
                        quote
                    )
                chain.append(quote)
        for group in pairs.values():
            for long, short in combinations(
                sorted(group, key=lambda q: q.strike, reverse=group[0].right == "put"), 2
            ):
                spread = vertical_structure(long.right)
                if vertical_debit(long, short, limits.vertical_fee_per_leg) is not None:
                    choices.append(
                        ComparisonCandidate(
                            structure=spread,
                            contract_symbol=long.contract_symbol,
                            short_symbol=short.contract_symbol,
                        )
                    )
        rejected = {
            row.contract_symbol: [issue.code for issue in row.issues]
            for row in report.contracts
            if not row.usable
        }
        omitted = {leg.contract_symbol for leg in snapshot.option_chain} - {
            leg.contract_symbol for leg in chain
        }
        if omitted:
            runtime.context.store.audit(
                "comparison_legs_excluded",
                {
                    "snapshot_id": snapshot_id,
                    "legs": {
                        leg.contract_symbol: {
                            "reasons": rejected.get(
                                leg.contract_symbol, ["ineligible_for_pricing_direction_or_terms"]
                            ),
                            "bid": leg.bid,
                            "ask": leg.ask,
                            "open_interest": leg.open_interest,
                        }
                        for leg in snapshot.option_chain
                        if leg.contract_symbol in omitted
                    },
                },
            )
        snapshot = snapshot.model_copy(update={"option_chain": chain})
        packet = ComparisonInput(
            thesis=ComparisonThesis(
                id=thesis.id,
                tickers=thesis.tickers,
                direction=thesis.direction,
                horizon=thesis.horizon,
                claim_ids=[claim.id for claim in thesis.claims],
            ),
            market_snapshot=snapshot,
            candidates=choices,
            max_loss_usd=portfolio.equity * limits.max_loss_pct_equity,
            share_loss_fraction=limits.share_loss_fraction,
            vertical_fee_per_leg=limits.vertical_fee_per_leg,
        )
        payload = packet.model_dump(mode="json")
        outputs = run_saved_tool(
            tool,
            payload,
            runtime.context.quant_sandbox,
            library_root=library,
            store=runtime.context.store,
        )
        result = QuantResult(
            id=new_id("quant"),
            thesis_id=thesis_id,
            snapshot_id=snapshot_id,
            status="complete",
            searched_tool_ids=[entry.id for entry in candidates],
            producer_commit=producer_commit(),
            dependency_hashes=tool.dependency_hashes,
            dependency_versions={
                e.id: e.version for e in entries(library) if e.id in tool.dependencies
            },
            tool_ids=[tool.id],
            tool_hashes={tool.id: tool.content_hash},
            gate_evidence_hashes={tool.id: gate_evidence[tool.id]},
            tool_versions={tool.id: tool.version},
            comparison_provenance=ComparisonProvenance(
                tool_id=tool.id,
                version=tool.version,
                source_hash=tool.content_hash,
                gate_hash=gate_evidence[tool.id],
                archive_hash=archive_hash,
                quote_source=snapshot.underlying.provenance.source,
                quote_as_of=snapshot.underlying.provenance.as_of,
                portfolio_snapshot_id=portfolio_id,
                risk_version=runtime.context.risk.version,
                max_loss_usd=packet.max_loss_usd,
                input_hash=hashlib.sha256(payload_bytes(payload)).hexdigest(),
            ),
            outputs=outputs,
            explanation="Canonical tool executed in the configured sandbox.",
        )
        if not runtime.context.store.put_record_once_with_audit(
            "quant_result",
            result.id,
            result,
            "quant_completed",
            {
                "quant_result_id": result.id,
                "tool_id": tool.id,
                "result_hash": result.content_hash(),
            },
        ):
            raise ValueError("Duplicate quant result identifier")
        if tool.tier == "specialized":
            enqueue_after_use(runtime.context.store, tool, "instrument comparison")
        return {"quant_result_ids": [result.id]}
    result = QuantResult(
        id=new_id("quant"),
        thesis_id=thesis_id,
        snapshot_id=snapshot_id,
        status="blocked",
        blocking_reason=build_blocker
        or (
            "No gate-passing canonical instrument-comparison tool is available; no quantitative "
            "recommendation was produced."
        ),
        searched_tool_ids=[entry.id for entry in candidates],
        tool_ids=[entry.id for entry in selected],
        tool_hashes={entry.id: entry.content_hash for entry in selected},
        explanation=(
            "Execution requires a matching canonical tool, validated market data, and sandbox."
        ),
    )
    runtime.context.store.put_record("quant_result", result.id, result)
    runtime.context.store.audit(
        "quant_blocked",
        {"quant_result_id": result.id, "thesis_id": thesis_id, "reason": result.blocking_reason},
    )
    return {"quant_result_ids": [result.id]}
