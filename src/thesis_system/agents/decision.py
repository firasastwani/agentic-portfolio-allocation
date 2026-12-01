"""Decision agent: disposes of every objection and reaches an outcome (plan section 11).
Stub until phase 4: always waits, since no analysis has run.
"""

from langgraph.runtime import Runtime

from thesis_system.domain.ticket import Decision, Objection
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id


def decide(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    store = runtime.context.store
    objections = [
        store.get_record("objection", oid, Objection) for oid in state.get("objection_ids", [])
    ]
    ledger = [
        objection.model_copy(
            update={
                "disposition": "unresolved",
                "rationale": "Decision analysis is not implemented; concern remains unresolved.",
            }
        )
        for objection in objections
    ]
    decision = Decision(
        id=new_id("decision"),
        outcome="wait",
        objections=ledger,
        what_would_change_mind="Real data, quant results, and critic review; agents are stubs.",
        model="stub",
        prompt_version="stub",
    )
    store.put_record("decision", decision.id, decision)
    return {"decision_id": decision.id}
