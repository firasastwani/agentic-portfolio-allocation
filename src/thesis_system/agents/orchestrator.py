"""Orchestrator: parse the thesis, enforce hard limits, assemble the ticket, gate on a human.

It does no analysis itself (plan section 3.1).
"""

from datetime import UTC, datetime

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from thesis_system.agents.thesis_parser import OfflineThesisParser, ThesisParse
from thesis_system.domain.thesis import Claim, Thesis
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.risk import check_ticket_limits
from thesis_system.storage import ApprovalDecision


def _materialize_thesis(raw_thesis: str, parsed: ThesisParse, model: str) -> Thesis:
    """Assign host-owned IDs and normalize the bounded parser output."""
    normalized_tickers = (ticker.strip().upper() for ticker in parsed.tickers if ticker.strip())
    tickers = list(dict.fromkeys(normalized_tickers))
    claims = [
        Claim(
            id=new_id("claim"),
            statement=claim.statement,
            kind=claim.kind,
            horizon=claim.horizon,
            confirm_if=claim.confirm_if,
            invalidate_if=claim.invalidate_if,
            user_confidence=claim.user_confidence,
        )
        for claim in parsed.claims
    ]
    return Thesis(
        id=new_id("thesis"),
        raw_text=raw_thesis,
        tickers=tickers,
        direction=parsed.direction,  # validated by Thesis after structured parsing
        horizon=parsed.horizon,
        claims=claims,
        stated_instrument=parsed.stated_instrument,
        clarification_questions=parsed.clarification_questions,
        parser_model=model,
        parser_prompt_version="orchestrator.parse_thesis.v1",
    )


def parse_thesis(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Parse and persist the only thesis record downstream nodes may consume."""
    parser = runtime.context.thesis_parser or OfflineThesisParser()
    parsed = parser.parse(state["raw_thesis"])
    thesis = _materialize_thesis(state["raw_thesis"], parsed, parser.model_name)
    runtime.context.store.put_record("thesis", thesis.id, thesis)
    runtime.context.store.audit(
        "thesis_parsed",
        {
            "thesis_id": thesis.id,
            "parser_model": thesis.parser_model,
            "parser_prompt_version": thesis.parser_prompt_version,
            "ticker_count": len(thesis.tickers),
            "claim_count": len(thesis.claims),
            "clarification_count": len(thesis.clarification_questions),
        },
    )
    return {"thesis_id": thesis.id}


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
