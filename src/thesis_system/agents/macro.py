"""Macro collection boundary; it fails closed until authorized current sources are wired."""

from langgraph.runtime import Runtime

from thesis_system.domain.evidence import EvidenceCollectionResult
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def macro(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    result = EvidenceCollectionResult(
        id=new_id("macro"),
        agent="macro",
        thesis_id=state["thesis_id"],
        status="blocked",
        blocking_reason="Authorized macro and sector sources are not configured.",
        explanation="No current macro facts or sector context were inferred from model knowledge.",
    )
    runtime.context.store.put_record("evidence_collection", result.id, result)
    runtime.context.store.audit(
        "macro_blocked", {"result_id": result.id, "thesis_id": result.thesis_id}
    )
    return {"macro_result_id": result.id, "evidence_ids": []}
