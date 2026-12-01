"""Host-controlled quant coordinator; no model output can bypass saved-tool gates."""

from langgraph.runtime import Runtime

from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.quant.generalization import enqueue_after_use
from thesis_system.quant.registry import search
from thesis_system.quant.runtime import run_saved_tool
from thesis_system.quant.workflow import bootstrap


def quant(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Search before analysis and persist a typed no-recommendation when capability is missing."""
    thesis_id = state["thesis_id"]
    snapshot_id = state.get("market_snapshot_id")
    # Every supported thesis ultimately needs a tool that compares no-trade, shares, and eligible
    # option structures. The empty bootstrap library therefore blocks safely rather than allowing
    # a language model to calculate those quantities in prose.
    library = runtime.context.quant_library
    candidates = search("instrument comparison", library_root=library)
    build_blocker = None
    if (
        snapshot_id
        and runtime.context.quant_author
        and runtime.context.quant_sandbox
        and not any(e.canonical and e.quantity == "instrument_comparison" for e in candidates)
    ):
        try:
            bootstrap(
                runtime.context.quant_author,
                runtime.context.quant_sandbox,
                runtime.context.store,
                root=library.parent,
            )
        except (OSError, ValueError) as error:
            build_blocker = f"Quant construction blocked ({type(error).__name__})."
        else:
            candidates = search("instrument comparison", library_root=library)
    selected = [
        entry
        for entry in candidates
        if entry.canonical
        and entry.quantity == "instrument_comparison"
        and entry.status != "demoted"
    ]
    gate_evidence = {
        e.id: digest
        for e in selected
        if (digest := runtime.context.store.promotion_evidence(e.id, e.version, e.content_hash))
    }
    selected = [e for e in selected if e.id in gate_evidence]
    if selected and snapshot_id and runtime.context.quant_sandbox is not None:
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
        chain = [q for q in snapshot.option_chain if q.contract_symbol in eligible]
        snapshot = snapshot.model_copy(update={"option_chain": chain})
        tool = selected[0]
        outputs = run_saved_tool(
            tool,
            {
                "thesis": thesis.model_dump(
                    mode="json", include={"id", "tickers", "direction", "horizon"}
                ),
                "market_snapshot": snapshot.model_dump(mode="json"),
            },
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
            tool_ids=[tool.id],
            tool_hashes={tool.id: tool.content_hash},
            gate_evidence_hashes={tool.id: gate_evidence[tool.id]},
            tool_versions={tool.id: tool.version},
            outputs=outputs,
            explanation="Canonical tool executed in the configured sandbox.",
        )
        runtime.context.store.put_record("quant_result", result.id, result)
        if tool.tier == "specialized":
            enqueue_after_use(runtime.context.store, tool, "instrument comparison")
        runtime.context.store.audit(
            "quant_completed", {"quant_result_id": result.id, "tool_id": tool.id}
        )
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
