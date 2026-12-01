"""Local reminders for dated invalidation conditions on reviewed recommendations."""

import hashlib
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import AwareDatetime, BaseModel

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.thesis import Thesis
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.validation import MarketDataValidator
from thesis_system.storage import Store


class PriceObservation(BaseModel):
    ticket_id: str
    ticket_hash: str
    position_state: Literal["manual_open", "closed", "not_placed"]
    opened_at: AwareDatetime | None = None
    snapshot: MarketSnapshot


class PriceNotice(BaseModel):
    ticker: str
    ticket_id: str
    rule: str
    bid: float
    as_of: AwareDatetime


def monitor_price(
    store: Store,
    journal: Path,
    observation: PriceObservation,
    now: datetime,
    validation: MarketDataValidationConfig,
) -> PriceNotice | None:
    if observation.position_state != "manual_open" or observation.opened_at is None:
        return None
    ticket = next((t for t in store.reviewed_tickets() if t.id == observation.ticket_id), None)
    snapshot = observation.snapshot
    if (
        ticket is None
        or ticket.content_hash() != observation.ticket_hash
        or ticket.decision.outcome not in {"proceed", "proceed_modified"}
        or snapshot.ticker != ticket.ticker
        or observation.opened_at < ticket.created_at
    ):
        return None
    proposal = ticket.decision.option_comparison or ticket.decision.share_comparison
    if proposal is None or ticket.limit_price is None:
        return None
    session = UsEquityMarketCalendar().session_at(now)
    report = MarketDataValidator(validation).validate(
        snapshot, now=now, market_is_open=session.market_is_open, purpose="pricing"
    )
    if not session.market_is_open or not report.usable_for_pricing:
        return None
    bid, provenance = snapshot.underlying.bid, snapshot.underlying.provenance
    if option := ticket.decision.option_comparison:
        options = [q for q in snapshot.option_chain if q.contract_symbol == option.contract_symbol]
        if len(options) != 1 or option.contract_symbol not in report.usable_contract_symbols:
            return None
        row = options[0]
        if (row.multiplier, row.right, row.strike, row.expiry) != (
            option.multiplier,
            option.right,
            option.strike,
            option.expiry,
        ):
            return None
        bid, provenance = row.bid, row.provenance
    if provenance.as_of < observation.opened_at or provenance.retrieved_at > now:
        return None
    if proposal.target_bid is not None and bid >= proposal.target_bid > ticket.limit_price:
        rule = "target_bid"
    elif (
        proposal.invalidation_bid is not None
        and bid <= proposal.invalidation_bid < ticket.limit_price
    ):
        rule = "invalidation_bid"
    else:
        return None
    notice = PriceNotice(
        ticker=snapshot.ticker, ticket_id=ticket.id, rule=rule, bid=bid, as_of=provenance.as_of
    )
    key = hashlib.sha256(f"{observation.ticket_hash}|{rule}".encode()).hexdigest()
    fresh = store.put_record_once_with_audit(
        "price_notice", key, notice, "price_notice", notice.model_dump(mode="json")
    )
    saved = store.get_record("price_notice", key, PriceNotice)
    directory = journal / "reviews"
    directory.mkdir(exist_ok=True, parents=True)
    destination = directory / f"{key}.md"
    if not destination.exists():
        with NamedTemporaryFile("w", dir=directory, delete=False) as record:
            record.write(
                f"# Price review\n\n{saved.ticker} {saved.rule}: {saved.bid} "
                f"at {saved.as_of.isoformat()} ({saved.ticket_id})\n"
            )
        Path(record.name).replace(destination)
    return saved if fresh else None


def due_reviews(store: Store, journal: Path, today: date) -> list[str]:
    messages = []
    for ticket in store.reviewed_tickets():
        thesis = store.get_record("thesis", ticket.thesis_id, Thesis)
        for claim in thesis.claims:
            for condition in claim.invalidate_if:
                if condition.observe_by is None or condition.observe_by > today:
                    continue
                key = f"{ticket.content_hash()}|{claim.id}|{condition.model_dump_json()}"
                notice_id = hashlib.sha256(key.encode()).hexdigest()
                due = condition.observe_by.isoformat()
                message = f"{ticket.id}: review {condition.description} ({condition.source}, {due})"
                fresh = store.record_due_review(notice_id, ticket.id, due, condition.description)
                # A retry repairs a missing projection after an interrupted audit-to-file write.
                directory = journal / "reviews"
                directory.mkdir(exist_ok=True, parents=True)
                destination = directory / f"{notice_id}.md"
                if not destination.exists():
                    with NamedTemporaryFile("w", dir=directory, delete=False) as record:
                        record.write(f"# Recommendation review due\n\n{message}\n")
                    Path(record.name).replace(destination)
                if fresh:
                    messages.append(message)
    return messages
