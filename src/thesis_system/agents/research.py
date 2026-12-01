"""Research collection boundary; it fails closed until authorized sources are wired."""

from langgraph.runtime import Runtime

from thesis_system.domain.evidence import EvidenceCollectionResult
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def research(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    result = EvidenceCollectionResult(
        id=new_id("research"),
        agent="research",
        thesis_id=state["thesis_id"],
        status="blocked",
        blocking_reason="Primary-source research retrieval is not configured.",
        explanation="No filings, earnings materials, insider records, or news were inferred.",
    )
    runtime.context.store.put_record("evidence_collection", result.id, result)
    runtime.context.store.audit(
        "research_blocked", {"result_id": result.id, "thesis_id": result.thesis_id}
    )
    return {"research_result_id": result.id, "evidence_ids": []}
