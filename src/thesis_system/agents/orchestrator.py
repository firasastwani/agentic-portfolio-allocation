"""Orchestrator: parse the thesis, enforce hard limits, assemble the ticket, gate on a human.

It does no analysis itself (plan section 3.1).
"""

from datetime import UTC, datetime

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.risk import check_ticket_limits
from thesis_system.storage import ApprovalDecision


def parse_thesis(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Split the raw thesis into testable claims (section 5). Stub: no parser model yet."""
    thesis_id = new_id("thesis")
    runtime.context.store.audit(
        "thesis_received", {"thesis_id": thesis_id, "raw_text": state["raw_thesis"]}
    )
    return {"thesis_id": thesis_id}


def assemble_ticket(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Apply hard risk limits to the decision and persist a draft ticket."""
    store, risk = runtime.context.store, runtime.context.risk
    decision = store.get_record("decision", state["decision_id"], Decision)
    ticket = Ticket(
        id=new_id("ticket"),
        thesis_id=state["thesis_id"],
        created_at=datetime.now(UTC),
        decision=decision,
        snapshot_id=state.get("market_snapshot_id"),
        quant_result_ids=state.get("quant_result_ids", []),
    )
    if ticket.structure is not None:
        if ticket.max_loss is None or ticket.equity_at_ticket is None:
            raise ValueError("A ticket with a structure must state max loss and equity.")
        check_ticket_limits(ticket.structure, ticket.max_loss, ticket.equity_at_ticket, risk.limits)
    store.save_ticket(ticket)
    store.audit(
        "ticket_created",
        {"ticket_id": ticket.id, "hash": ticket.content_hash(), "risk_version": risk.version},
    )
    return {"ticket_id": ticket.id}


def human_gate(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Pause for Firas. Only the exact answer "approve" approves.

    Re-runs from the top on resume, so everything before `interrupt` must be side-effect free.
    """
    store = runtime.context.store
    ticket = store.get_ticket(state["ticket_id"])
    if ticket is None:
        raise KeyError(f"Ticket {state['ticket_id']!r} not found")
    answer = interrupt({"ticket_id": ticket.id, "question": "approve or reject?"})
    decision: ApprovalDecision = "approved" if answer == "approve" else "rejected"
    store.record_approval(ticket, decision)
    store.audit(f"ticket_{decision}", {"ticket_id": ticket.id, "hash": ticket.content_hash()})
    return {"approval": decision}
