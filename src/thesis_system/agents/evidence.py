"""Persist only evidence associated with claims from this run."""

from collections.abc import Sequence

from langgraph.runtime import Runtime

from thesis_system.domain.evidence import (
    EvidenceCollectionAgent,
    EvidenceCollectionResult,
    ResearchEvidence,
)
from thesis_system.domain.thesis import Thesis
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def collect(
    agent: EvidenceCollectionAgent, state: RunState, runtime: Runtime[RunContext]
) -> RunState:
    store = runtime.context.store
    provider = runtime.context.evidence_source
    rows: Sequence[ResearchEvidence] = []
    reason = "Authorized source retrieval is not configured."
    if provider is not None:
        thesis = store.get_record("thesis", state["thesis_id"], Thesis)
        try:
            rows = provider(agent, thesis)
        except (OSError, ValueError):
            reason = "Source retrieval or normalization failed."
        else:
            reason = "The source returned no claim-linked evidence."
        claim_ids = {claim.id for claim in thesis.claims}
        if len(rows) > 128 or any(row.claim_id not in claim_ids for row in rows):
            raise ValueError("Evidence exceeds the run boundary or references an unknown claim.")
    ids = []
    for row in rows:
        saved = row.model_copy(update={"id": new_id("evidence")})
        store.put_record("evidence", saved.id, saved)
        ids.append(saved.id)
    result = EvidenceCollectionResult(
        id=new_id(agent),
        thesis_id=state["thesis_id"],
        agent=agent,
        status="complete" if ids else "blocked",
        blocking_reason=None if ids else reason,
        evidence_ids=ids,
        explanation="Claim-linked source collection.",
    )
    store.put_record("evidence_collection", result.id, result)
    store.audit(f"{agent}_{result.status}", {"result_id": result.id, "thesis_id": result.thesis_id})
    if agent == "macro":
        return {"macro_result_id": result.id, "evidence_ids": ids}
    return {"research_result_id": result.id, "evidence_ids": ids}
