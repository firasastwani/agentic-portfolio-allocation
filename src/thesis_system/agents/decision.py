"""Apply the objection ledger and host risk policy to a supported recommendation."""

from math import isclose
from typing import Literal

from langgraph.runtime import Runtime
from pydantic import ValidationError

from thesis_system.domain.evidence import ResearchEvidence
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import LongOptionComparison, QuantResult, ShareComparison
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Decision, Objection
from thesis_system.errors import RiskLimitError
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.quant.registry import entries
from thesis_system.quant.runtime import run_saved_tool
from thesis_system.quant.sandbox import SandboxError
from thesis_system.risk import check_ticket_limits, max_loss, position_notional, reviewed_quantity


def _review_candidate(
    state: RunState, runtime: Runtime[RunContext]
) -> ShareComparison | LongOptionComparison | None:
    store = runtime.context.store
    if not state.get("claims_confirmed") or len(state.get("quant_result_ids", [])) != 1:
        return None
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    if thesis.direction not in {"bullish", "bearish"} or not thesis.claims:
        return None
    result = store.get_record("quant_result", state["quant_result_ids"][0], QuantResult)
    snapshot_id = state.get("market_snapshot_id")
    portfolio_id = state.get("portfolio_snapshot_id")
    if not snapshot_id or not portfolio_id or result.status != "complete":
        return None
    if result.thesis_id != thesis.id or result.snapshot_id != snapshot_id:
        return None
    snapshot = store.get_record("market_snapshot", snapshot_id, MarketSnapshot)
    report = store.get_record("market_validation", snapshot_id, MarketDataValidationReport)
    if runtime.context.quant_sandbox is not None:
        provenance = result.comparison_provenance
        pipeline = runtime.context.market_data
        if (
            not provenance
            or not pipeline
            or provenance.portfolio_snapshot_id != portfolio_id
            or provenance.risk_version != runtime.context.risk.version
            or result.tool_ids != [provenance.tool_id]
            or not store.verified_quant_result(result.id, result.content_hash())
        ):
            return None
        try:
            if (
                pipeline.verified_archive_hash(snapshot, report) != provenance.archive_hash
                or provenance.version != result.tool_versions.get(provenance.tool_id)
                or provenance.source_hash != result.tool_hashes.get(provenance.tool_id)
                or provenance.gate_hash
                != store.promotion_evidence(
                    provenance.tool_id, provenance.version, provenance.source_hash
                )
            ):
                return None
        except (ValueError, OSError):
            return None
    portfolio = store.get_record("portfolio", portfolio_id, PortfolioContext)
    now = runtime.context.review_clock()
    portfolio_age = (now - portfolio.retrieved_at).total_seconds()
    if (
        report.snapshot_id != snapshot_id
        or report.snapshot_issues
        or portfolio.has_overlap
        or not 0 <= portfolio_age <= runtime.context.risk.limits.portfolio_max_age_seconds
        or portfolio.ticker != snapshot.ticker
        or thesis.tickers != [snapshot.ticker]
    ):
        return None
    evidence = [
        store.get_record("evidence", eid, ResearchEvidence) for eid in state.get("evidence_ids", [])
    ]
    supported = {
        e.claim_id
        for e in evidence
        if e.kind == "fact"
        and e.direction == "supports"
        and e.source_tier == "primary"
        and e.published_at is not None
        and e.published_at <= e.retrieved_at.date()
        and e.retrieved_at <= now
    }
    if any(claim.id not in supported for claim in thesis.claims):
        return None
    try:
        limits = runtime.context.risk.limits
        if "option_comparison" in result.outputs:
            if len(result.tool_ids) != 1 or "share_comparison" in result.outputs:
                return None
            tool = result.tool_ids[0]
            gate = store.promotion_evidence(
                tool, result.tool_versions.get(tool, 0), result.tool_hashes.get(tool, "")
            )
            if not gate or gate != result.gate_evidence_hashes.get(tool):
                return None
            option = LongOptionComparison.model_validate(result.outputs["option_comparison"])
            rows = [q for q in snapshot.option_chain if q.contract_symbol == option.contract_symbol]
            if len(rows) != 1 or option.contract_symbol not in report.usable_contract_symbols:
                return None
            quote = rows[0]
            pipeline = runtime.context.market_data
            if (
                pipeline is None
                or pipeline.option_review_deadline(snapshot, option.contract_symbol, now) is None
                or option.ticker != snapshot.ticker
                or option.right != quote.right
                or option.right != ("call" if thesis.direction == "bullish" else "put")
                or option.strike != quote.strike
                or option.expiry != quote.expiry
                or option.expiry <= quote.provenance.as_of.date()
                or option.expiry <= now.date()
                or option.multiplier != quote.multiplier
                or option.limit_price != quote.ask
                or quote.implied_volatility is None
            ):
                return None
            structure: Literal["long_call", "long_put"] = (
                "long_call" if option.right == "call" else "long_put"
            )
            loss = max_loss(
                structure,
                limits,
                debit=position_notional(option.limit_price, option.quantity, option.multiplier),
                fees=option.fees,
            )
            check_ticket_limits(structure, loss, portfolio.equity, limits)
            return option
        if thesis.direction != "bullish":
            return None
        proposal = ShareComparison.model_validate(result.outputs.get("share_comparison"))
        if proposal.ticker != snapshot.ticker or proposal.limit_price != snapshot.underlying.ask:
            return None
        notional = position_notional(proposal.limit_price, proposal.quantity)
        if notional + proposal.fees > portfolio.equity:
            return None
        loss = max_loss("shares", limits, share_notional=notional, fees=proposal.fees)
        check_ticket_limits("shares", loss, portfolio.equity, limits)
    except (ValidationError, RiskLimitError, OverflowError):
        return None
    return proposal


def _verified_break_even(
    option: LongOptionComparison, quantity: int, context: RunContext, result_id: str
) -> bool:
    if context.quant_sandbox is None:
        return False
    try:
        tools = [
            tool
            for tool in entries(context.quant_library)
            if tool.quantity == "payoff_break_even"
            and tool.canonical
            and tool.tier == "general"
            and not tool.dependencies
            and tool.status != "demoted"
        ]
        if len(tools) != 1:
            return False
        tool = tools[0]
        receipt = context.store.promotion_evidence(tool.id, tool.version, tool.content_hash)
        if not receipt:
            return False
        payload = option.model_dump(
            include={"right", "strike", "limit_price", "multiplier", "fees"}
        )
        payload["quantity"] = quantity
        output = run_saved_tool(
            tool,
            payload,
            context.quant_sandbox,
            library_root=context.quant_library,
            store=context.store,
        )
        value = output.get("break_even")
        agrees = (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and isclose(value, option.break_even, rel_tol=0, abs_tol=1e-8)
        )
    except (OSError, ValueError, OverflowError, SandboxError):
        return False
    context.store.audit(
        "break_even_cross_check",
        {
            "quant_result_id": result_id,
            "quantity": quantity,
            "tool_id": tool.id,
            "version": tool.version,
            "content_hash": tool.content_hash,
            "receipt": receipt,
            "agrees": agrees,
        },
    )
    return agrees


def decide(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    store = runtime.context.store
    objections = [
        store.get_record("objection", oid, Objection) for oid in state.get("objection_ids", [])
    ]
    ledger = [
        objection.model_copy(
            update={
                "disposition": "unresolved",
                "rationale": f"Await evidence addressing {objection.target} before recommendation.",
            }
        )
        for objection in objections
    ]
    proposal = _review_candidate(state, runtime)
    modified = False
    if proposal:
        quantity = reviewed_quantity(proposal.quantity, ledger, runtime.context.risk.limits)
        if (
            quantity
            and isinstance(proposal, LongOptionComparison)
            and not _verified_break_even(
                proposal, quantity, runtime.context, state["quant_result_ids"][0]
            )
        ):
            quantity = 0
        modified = 0 < quantity < proposal.quantity
        if modified:
            for objection in ledger:
                if objection.severity == "material":
                    objection.rationale = (
                        f"Retained as unresolved. Policy reduces size from {proposal.quantity} "
                        f"to {quantity} across the unresolved material objections."
                    )
        if quantity == 0:
            proposal = None
    decision = Decision(
        id=new_id("decision"),
        outcome="proceed_modified" if modified else ("proceed" if proposal else "wait"),
        share_comparison=proposal if isinstance(proposal, ShareComparison) else None,
        option_comparison=proposal if isinstance(proposal, LongOptionComparison) else None,
        evidence_ids=sorted(state.get("evidence_ids", [])),
        objections=ledger,
        what_would_change_mind=proposal.change_mind
        if proposal
        else (
            " ".join(item.text for item in ledger)
            or "A supported, risk-checked proposal is required."
        ),
        model="deterministic-instrument-review",
        prompt_version="decision.instruments.v3",
    )
    store.put_record("decision", decision.id, decision)
    return {"decision_id": decision.id}
