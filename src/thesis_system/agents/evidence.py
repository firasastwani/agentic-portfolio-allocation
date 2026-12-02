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
from thesis_system.storage import Store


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
    claim_index: dict[str, list[str]] = {}
    for row in rows:
        saved = row.model_copy(update={"id": new_id("evidence")})
        store.put_record("evidence", saved.id, saved)
        ids.append(saved.id)
        claim_index.setdefault(saved.claim_id, []).append(saved.id)
    result = EvidenceCollectionResult(
        id=new_id(agent),
        thesis_id=state["thesis_id"],
        agent=agent,
        status="complete" if ids else "blocked",
        blocking_reason=None if ids else reason,
        evidence_ids=ids,
        claim_evidence_ids=claim_index,
        explanation="Claim-linked source collection.",
    )
    store.put_record("evidence_collection", result.id, result)
    store.audit(f"{agent}_{result.status}", {"result_id": result.id, "thesis_id": result.thesis_id})
    if agent == "macro":
        return {"macro_result_id": result.id, "evidence_ids": ids}
    return {"research_result_id": result.id, "evidence_ids": ids}


def claim_evidence(
    store: Store, state: RunState, thesis: Thesis, selected: set[str]
) -> list[ResearchEvidence]:
    """Resolve only this thesis's collection IDs and requested claims."""
    own_claims = {claim.id for claim in thesis.claims}
    if thesis.id != state["thesis_id"] or not selected <= own_claims:
        raise ValueError("Evidence request outside active thesis")
    reachable = set()
    rows = []
    for agent, rid in (
        ("research", state.get("research_result_id")),
        ("macro", state.get("macro_result_id")),
    ):
        if not rid:
            continue
        group = store.get_record("evidence_collection", rid, EvidenceCollectionResult)
        if group.thesis_id != thesis.id or group.agent != agent:
            raise ValueError("Evidence collection outside active thesis")
        reachable.update(group.evidence_ids)
        indexed = group.claim_evidence_ids
        if indexed is None:
            candidates = group.evidence_ids  # Old collections predate the claim index.
        else:
            if set(indexed) - own_claims or {i for ids in indexed.values() for i in ids} != set(
                group.evidence_ids
            ):
                raise ValueError("Evidence index differs from collection")
            candidates = [
                eid for claim_id, ids in indexed.items() if claim_id in selected for eid in ids
            ]
        for eid in candidates:
            row = store.get_record("evidence", eid, ResearchEvidence)
            if (
                row.id != eid
                or row.claim_id not in own_claims
                or (indexed is not None and eid not in indexed.get(row.claim_id, []))
            ):
                raise ValueError("Evidence record outside active claim")
            if row.claim_id in selected:
                rows.append(row)
    if reachable != set(state.get("evidence_ids", [])):
        raise ValueError("Checkpoint evidence differs from thesis collections")
    return rows
