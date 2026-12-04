"""Orchestrator: parse the thesis, enforce hard limits, assemble the ticket, gate on a human.

It does no analysis itself (plan section 3.1).
"""

from datetime import timedelta

from langgraph.runtime import Runtime
from langgraph.types import interrupt
from pydantic import ValidationError

from thesis_system.agents.decision import review_vertical_ticket
from thesis_system.agents.thesis_parser import (
    PROMPT_VERSION,
    OfflineThesisParser,
    ThesisParse,
    select_question,
)
from thesis_system.domain.ladder import ManualLadder
from thesis_system.domain.macro import MacroProfile, check_current
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.portfolio import PortfolioContext
from thesis_system.domain.quant import QuantResult
from thesis_system.domain.thesis import Claim, Thesis
from thesis_system.domain.ticket import Decision, Ticket
from thesis_system.graph.state import RunContext, RunState
from thesis_system.ids import new_id
from thesis_system.journal import write_journal
from thesis_system.manual_ladder import manual_preview
from thesis_system.market_data.validation import MarketDataValidationReport
from thesis_system.risk import check_ticket_limits, max_loss, position_notional, reviewed_quantity
from thesis_system.storage import ApprovalDecision
from thesis_system.verticals import vertical_structure


def _materialize_thesis(raw_thesis: str, parsed: ThesisParse, model: str) -> Thesis:
    """Assign host-owned IDs and normalize the bounded parser output."""
    normalized_tickers = (ticker.strip().upper() for ticker in parsed.tickers if ticker.strip())
    tickers = list(dict.fromkeys(normalized_tickers))
    claims = [
        Claim(
            id=new_id("claim"),
            statement=claim.statement,
            kind=claim.kind,
            filing_assertion=claim.filing_assertion,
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
        asset_class=parsed.asset_class,
        stated_instrument=parsed.stated_instrument,
        clarification_questions=parsed.clarification_questions,
        assumptions=parsed.assumptions,
        question=parsed.question,
        parser_model=model,
        parser_prompt_version=PROMPT_VERSION,
    )


def parse_thesis(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Parse and persist the only thesis record downstream nodes may consume."""
    parser = runtime.context.thesis_parser or OfflineThesisParser()
    invalid_symbol = False
    dialogue = state.get("dialogue", [])
    source = state["raw_thesis"]
    if dialogue:
        source += "\n\nClarification dialogue:\n" + "\n".join(
            f"{speaker}: {message}" for speaker, message in dialogue
        )
    assemble = getattr(parser, "assemble", None)
    assembled = assemble(source) if dialogue and assemble else None
    try:
        mode = state.get("intake_mode", "relaxed")
        answered_keys = state.get("answered_keys", [])
        parse_intake = getattr(parser, "parse_intake", None)
        if parse_intake is not None:
            parsed = parse_intake(source, mode, answered_keys)
        else:
            parsed = parser.parse(assembled or source)
            if parsed.question or ("intake_mode" in state and not parsed.clarification_questions):
                parsed = select_question(parsed, mode, answered_keys)
    except ValidationError as error:
        if not all(e["loc"] == ("tickers",) for e in error.errors()):
            raise
        invalid_symbol = True
        parsed = ThesisParse(direction="neutral", horizon="unknown")
    thesis = _materialize_thesis(
        assembled or parsed.draft_thesis or source, parsed, parser.model_name
    )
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
    reason = ""
    if (
        invalid_symbol
        or (len(thesis.tickers) > 1 and not (thesis.question and thesis.question.key == "company"))
        or thesis.asset_class == "unsupported"
        or (not thesis.tickers and not thesis.clarification_questions and not thesis.question)
    ):
        reason = (
            "Unsupported underlying or ticker universe. Supply one valid US equity or ETF ticker."
        )
    return {"thesis_id": thesis.id, "preflight_reason": reason}


def confirm_claims(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    thesis = runtime.context.store.get_record("thesis", state["thesis_id"], Thesis)
    question = thesis.question
    blocked = question.required if question else bool(thesis.clarification_questions)
    ready = bool(thesis.claims and len(thesis.tickers) == 1 and not blocked)
    answer = interrupt(
        {
            "stage": "claims",
            "answered": len(state.get("dialogue", [])) // 2,
            "draft": thesis.raw_text,
            "reply_available": bool(thesis.clarification_questions)
            and len(state.get("dialogue", [])) < 12,
            "thesis_id": thesis.id,
            "tickers": thesis.tickers,
            "direction": thesis.direction,
            "horizon": thesis.horizon,
            "claims": [claim.model_dump(mode="json") for claim in thesis.claims],
            "clarifications": thesis.clarification_questions,
            "intake_mode": state.get("intake_mode", "relaxed"),
            "assumptions": thesis.assumptions,
            "question": question.model_dump(mode="json")
            if question and thesis.clarification_questions
            else None,
            "blocked_reason": "The previous answer leaves the intended "
            + question.key.replace("_", " ")
            + " unclear. Edit the thesis to clarify."
            if question and blocked and not thesis.clarification_questions
            else None,
            "ready": ready,
        }
    )
    if isinstance(answer, dict) and answer.get("intake_mode") in ("relaxed", "hands_on"):
        return {"intake_mode": answer["intake_mode"], "claims_confirmed": False}
    if ready and (answer == "confirm" or (answer == {"skip": True} and question)):
        runtime.context.store.audit("claims_confirmed", {"thesis_id": thesis.id})
        return {"claims_confirmed": True}
    if isinstance(answer, dict) and isinstance(answer.get("edit"), str) and answer["edit"].strip():
        return {
            "raw_thesis": answer["edit"].strip(),
            "dialogue": [],
            "answered_keys": [],
            "claims_confirmed": False,
        }
    if isinstance(answer, dict) and isinstance(answer.get("reply"), str):
        reply = answer["reply"].strip()
        turns = state.get("dialogue", [])
        if thesis.clarification_questions and len(turns) < 12 and 0 < len(reply) <= 4000:
            questions = thesis.clarification_questions[0][:4000]
            return {
                "answered_keys": [*state.get("answered_keys", []), question.key]
                if question
                else [],
                "dialogue": [*turns, ("Assistant", questions), ("User", reply)],
                "claims_confirmed": False,
            }
    raise ValueError("Claim review requires a corrected thesis or confirmation of complete claims.")


def assemble_ticket(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    """Apply hard risk limits to the decision and persist a draft ticket."""
    store, risk = runtime.context.store, runtime.context.risk
    decision = store.get_record("decision", state["decision_id"], Decision)
    ticket = Ticket(
        id=new_id("ticket"),
        thesis_id=state["thesis_id"],
        created_at=runtime.context.review_clock(),
        replay_provenance=runtime.context.replay_provenance,
        decision=decision,
        snapshot_id=state.get("market_snapshot_id"),
        quant_result_ids=state.get("quant_result_ids", []),
    )
    proposal = (
        decision.vertical_comparison or decision.option_comparison or decision.share_comparison
    )
    if len(ticket.quant_result_ids) == 1:
        result = store.get_record("quant_result", ticket.quant_result_ids[0], QuantResult)
        ticket.comparison_provenance = result.comparison_provenance
    if proposal is not None and decision.outcome in {"proceed", "proceed_modified"}:
        portfolio = store.get_record("portfolio", state["portfolio_snapshot_id"], PortfolioContext)
        ticket.structure = "shares"
        ticket.ticker = proposal.ticker
        quantity = reviewed_quantity(proposal.quantity, decision.objections, risk.limits)
        if quantity <= 0 or (quantity != proposal.quantity) != (
            decision.outcome == "proceed_modified"
        ):
            raise ValueError("Decision outcome conflicts with objection sizing")
        ticket.quantity = quantity
        ticket.limit_price = proposal.limit_price
        ticket.equity_at_ticket = portfolio.equity
        ticket.max_loss = max_loss(
            "shares",
            risk.limits,
            share_notional=position_notional(proposal.limit_price, quantity),
            fees=proposal.fees,
        )
        if vertical := decision.vertical_comparison:
            ticket.decision.vertical_comparison = vertical.model_copy(
                update={
                    "quantity": quantity,
                    "fees": position_notional(risk.limits.vertical_fee_per_leg, quantity, 2),
                }
            )
        if option := ticket.decision.vertical_comparison or decision.option_comparison:
            ticket.structure = (
                vertical_structure(option.right)
                if decision.vertical_comparison
                else "long_call"
                if option.right == "call"
                else "long_put"
            )
            ticket.max_loss = max_loss(
                ticket.structure,
                risk.limits,
                debit=position_notional(option.limit_price, quantity, option.multiplier),
                fees=option.fees,
            )
    if ticket.structure is not None:
        if ticket.max_loss is None or ticket.equity_at_ticket is None:
            raise ValueError("A ticket with a structure must state max loss and equity.")
        check_ticket_limits(ticket.structure, ticket.max_loss, ticket.equity_at_ticket, risk.limits)
    reference = runtime.context.replay_price_reference
    pipeline = runtime.context.market_data
    if not state.get("closed_session"):
        if not ticket.structure:
            ticket.manual_ladder = ManualLadder(reason="No trade was recommended.")
        elif reference and pipeline and ticket.snapshot_id:
            snapshot = store.get_record("market_snapshot", ticket.snapshot_id, MarketSnapshot)
            ticket.manual_ladder = manual_preview(
                ticket,
                snapshot,
                reference,
                risk.limits,
                pipeline.validation_policy,
                ticket.created_at,
                risk.manual_walk,
                store.get_record(
                    "portfolio", state["portfolio_snapshot_id"], PortfolioContext
                ).retrieved_at
                + timedelta(seconds=risk.limits.portfolio_max_age_seconds),
            )
        else:
            ticket.manual_ladder = ManualLadder(
                reason="Independent fair cap, tick and fee reference unavailable."
            )
    store.save_ticket(ticket)
    if runtime.context.journal_dir is not None and not state.get("closed_session"):
        write_journal(runtime.context.journal_dir, ticket, store, state.get("evidence_ids", []))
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
    if not ticket.reviewable:
        return {}
    answer = interrupt({"ticket_id": ticket.id, "question": "approve or reject?"})
    decision: ApprovalDecision = "approved" if answer == "approve" else "rejected"
    now = runtime.context.review_clock()
    if decision == "approved" and (profile_id := state.get("macro_profile_id")):
        try:
            if not runtime.context.macro_source:
                raise ValueError("Macro observations unavailable.")
            thesis = store.get_record("thesis", state["thesis_id"], Thesis)
            prior = store.get_record("macro_profile", profile_id, MacroProfile)
            check_current(prior, runtime.context.macro_source(thesis), thesis, now)
        except (KeyError, OSError, ValueError):
            decision = "rejected"
            store.audit("macro_review_rejected", {"ticket_id": ticket.id})
    deadline = None
    option = ticket.decision.vertical_comparison or ticket.decision.option_comparison
    if decision == "approved" and (origin := ticket.comparison_provenance):
        try:
            if ticket.snapshot_id is None or runtime.context.market_data is None:
                raise ValueError("Missing archived comparison input")
            archived = store.get_record("market_snapshot", ticket.snapshot_id, MarketSnapshot)
            if len(ticket.quant_result_ids) != 1:
                raise ValueError("Missing comparison result")
            result = store.get_record("quant_result", ticket.quant_result_ids[0], QuantResult)
            if result.comparison_provenance != origin or not store.verified_quant_result(
                result.id, result.content_hash()
            ):
                raise ValueError("Comparison result differs from execution audit")
            validation = store.get_record(
                "market_validation", ticket.snapshot_id, MarketDataValidationReport
            )
            if (
                runtime.context.market_data.verified_archive_hash(archived, validation)
                != origin.archive_hash
                or store.promotion_evidence(origin.tool_id, origin.version, origin.source_hash)
                != origin.gate_hash
            ):
                raise ValueError("Comparison provenance changed")
        except (KeyError, ValueError, OSError):
            decision = "rejected"
            store.audit("comparison_provenance_rejected", {"ticket_id": ticket.id})
    if decision == "approved" and option is not None:
        if ticket.decision.vertical_comparison and not review_vertical_ticket(
            ticket, state, runtime
        ):
            decision = "rejected"
            store.audit("vertical_review_rejected", {"ticket_id": ticket.id})
        pipeline = runtime.context.market_data
        if pipeline and ticket.snapshot_id:
            snapshot = store.get_record("market_snapshot", ticket.snapshot_id, MarketSnapshot)
            deadline = pipeline.option_review_deadline(snapshot, option.contract_symbol, now)
            if vertical := ticket.decision.vertical_comparison:
                short_deadline = pipeline.option_review_deadline(
                    snapshot, vertical.short_symbol, now
                )
                deadline = min(deadline, short_deadline) if deadline and short_deadline else None
        if deadline is None:
            decision = "rejected"
            store.audit("option_review_expired", {"ticket_id": ticket.id})
    if decision == "approved" and ticket.structure == "shares":
        pipeline = runtime.context.market_data
        if pipeline and ticket.snapshot_id:
            snapshot = store.get_record("market_snapshot", ticket.snapshot_id, MarketSnapshot)
            deadline = pipeline.share_review_deadline(snapshot, now)
            if deadline:
                try:
                    fresh = pipeline.collect(snapshot.ticker, purpose="pricing")
                    now = runtime.context.review_clock()
                    new_deadline = pipeline.share_review_deadline(fresh.snapshot, now)
                    if (
                        fresh.report.usable_for_pricing
                        and new_deadline
                        and now < deadline
                        and fresh.snapshot.ticker == ticket.ticker
                        and fresh.snapshot.underlying.ask == ticket.limit_price
                    ):
                        deadline = min(deadline, new_deadline, now + timedelta(minutes=2))
                    else:
                        deadline = None
                except Exception:
                    # A provider failure cannot authorize a previously priced draft.
                    deadline = None
        if deadline is None:
            decision = "rejected"
            store.audit("share_review_expired", {"ticket_id": ticket.id})
    store.record_approval(ticket, decision, expires_at=deadline, now=now)
    if runtime.context.journal_dir is not None:
        write_journal(runtime.context.journal_dir, ticket, store, state.get("evidence_ids", []))
    store.audit(f"ticket_{decision}", {"ticket_id": ticket.id, "hash": ticket.content_hash()})
    return {"approval": decision}
