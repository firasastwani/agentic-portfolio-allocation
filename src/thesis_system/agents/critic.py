"""Identify missing evidence and candidate risks from the persisted run."""

from langgraph.runtime import Runtime

from thesis_system.agents.evidence import claim_evidence
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Objection
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def critique(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    store = runtime.context.store
    thesis = store.get_record("thesis", state["thesis_id"], Thesis)
    evidence = claim_evidence(store, state, thesis, {c.id for c in thesis.claims})
    ledger: list[Objection] = []

    def missing(target: str, reason: str) -> None:
        ledger.append(
            Objection(id=new_id("objection"), severity="fatal", target=target, text=reason)
        )

    unresolved = (
        thesis.question.required if thesis.question else bool(thesis.clarification_questions)
    )
    if not thesis.claims or unresolved:
        missing(thesis.id, "The thesis needs clarification before it can be tested.")
    for claim in thesis.claims:
        contrary: dict[str, Objection] = {}
        items = [row for row in evidence if row.claim_id == claim.id]
        if not any(row.kind == "fact" and row.direction == "supports" for row in items):
            missing(claim.id, f"No sourced fact supports this claim: {claim.statement}")
        for row in items:
            if row.direction == "contradicts":
                identity = row.model_dump_json(exclude={"id", "retrieved_at"})
                if identity in contrary:
                    contrary[identity].evidence_ids.append(row.id)
                    continue
                ledger.append(
                    Objection(
                        id=new_id("objection"),
                        severity="material",
                        target=claim.id,
                        text=row.statement,
                        evidence_ids=[row.id],
                    )
                )
                contrary[identity] = ledger[-1]
    if state.get("portfolio_status") == "overlap":
        missing(
            "portfolio", "Current positions overlap this thesis. Portfolio risk remains unresolved."
        )
    elif state.get("portfolio_status") == "stale":
        missing(
            "portfolio", "Portfolio data is stale or future-dated. Portfolio risk was not assessed."
        )
    elif state.get("portfolio_status") == "unavailable" or not state.get("portfolio_snapshot_id"):
        missing("portfolio", "Current read-only portfolio context is unavailable.")
    quant_results = [
        store.get_record("quant_result", qid, QuantResult)
        for qid in state.get("quant_result_ids", [])
    ]
    if not quant_results or any(q.status != "complete" for q in quant_results):
        missing("instrument_comparison", "A gated quantitative comparison is required.")
    for objection in ledger:
        store.put_record("objection", objection.id, objection)
    return {"objection_ids": [item.id for item in ledger]}
