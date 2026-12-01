"""Execution agent: submits an approved ticket's orders through the human-written gateway.

Accepts only a persisted `ticket_id`; approval is read from the database, never from graph
state (plan sections 3.4 and 9). Off during the recommend-only rollout.
"""

from langgraph.runtime import Runtime

from thesis_system.errors import ExecutionDisabledError
from thesis_system.graph.state import RunContext, RunState
from thesis_system.risk import require_execution_enabled


def execute(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    store, risk = runtime.context.store, runtime.context.risk
    ticket_id = state["ticket_id"]
    if store.latest_approval(ticket_id) != "approved":
        raise PermissionError(f"Ticket {ticket_id!r} has no approval on record.")
    try:
        require_execution_enabled(risk.execution)
    except ExecutionDisabledError as e:
        store.audit("execution_skipped", {"ticket_id": ticket_id, "reason": str(e)})
        return {"placed": "not_placed"}
    raise NotImplementedError("Execution gateway arrives in phase 7.")
