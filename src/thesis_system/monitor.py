"""Local reminders for dated invalidation conditions on reviewed recommendations."""

import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.market import MarketSnapshot
from thesis_system.domain.thesis import Thesis
from thesis_system.domain.ticket import Ticket
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.validation import MarketDataValidator
from thesis_system.storage import Store


class EntryBaseline(BaseModel):
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    iv: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class PriceObservation(BaseModel):
    ticket_id: str
    ticket_hash: str
    position_state: Literal["manual_open", "closed", "not_placed"]
    opened_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None
    entry: EntryBaseline | None = None
    snapshot: MarketSnapshot | None = None
    next_earnings: date | None = None
    earnings_as_of: AwareDatetime | None = None


class PriceNotice(BaseModel):
    ticker: str
    ticket_id: str
    rule: str
    bid: float
    as_of: AwareDatetime
    observed_value: float | None = None


class MonitorResult(BaseModel):
    status: Literal["checked", "skipped", "invalid", "duplicate", "closed"]
    reasons: list[str] = Field(default_factory=list)
    notices: list[PriceNotice] = Field(default_factory=list)


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _project(store: Store, journal: Path) -> None:
    with store._connect() as conn:
        rows = conn.execute("SELECT id,body FROM record WHERE kind='price_notice'").fetchall()
    directory = journal / "reviews"
    for key, body in rows:
        destination = directory / f"{key}.md"
        if destination.exists():
            continue
        notice = PriceNotice.model_validate_json(body)
        value = notice.bid if notice.observed_value is None else notice.observed_value
        directory.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile("w", dir=directory, delete=False) as record:
            record.write(
                f"# Price review\n\n{notice.ticker} {notice.rule}: {value} "
                f"at {notice.as_of.isoformat()} ({notice.ticket_id})\n"
            )
        Path(record.name).replace(destination)


def _evaluate(
    ticket: Ticket,
    obs: PriceObservation,
    now: datetime,
    entry: EntryBaseline,
    validation: MarketDataValidationConfig,
) -> tuple[MonitorResult, datetime | None]:
    def invalid(reason: str) -> tuple[MonitorResult, None]:
        return MonitorResult(status="invalid", reasons=[reason]), None

    snapshot = obs.snapshot
    option = ticket.decision.option_comparison
    proposal = option or ticket.decision.share_comparison
    if snapshot is None or snapshot.ticker != ticket.ticker or proposal is None:
        return invalid("missing_or_mismatched_snapshot")
    session = UsEquityMarketCalendar().session_at(now.replace(second=0, microsecond=0))
    if not session.market_is_open:
        return MonitorResult(status="skipped", reasons=["outside_regular_session"]), None
    report = MarketDataValidator(validation).validate(
        snapshot, now=now, market_is_open=True, purpose="pricing"
    )
    if not report.usable_for_pricing:
        return invalid(",".join(i.code for i in report.snapshot_issues if i.level == "error"))
    bid, provenance = snapshot.underlying.bid, snapshot.underlying.provenance
    iv = None
    if option:
        matches = [q for q in snapshot.option_chain if q.contract_symbol == option.contract_symbol]
        if len(matches) != 1 or option.contract_symbol not in report.usable_contract_symbols:
            return invalid("missing_or_unusable_contract")
        row = matches[0]
        if (row.multiplier, row.right, row.strike, row.expiry) != (
            option.multiplier,
            option.right,
            option.strike,
            option.expiry,
        ):
            return invalid("contract_terms_mismatch")
        bid, provenance, iv = row.bid, row.provenance, row.implied_volatility
    for source in (snapshot.underlying.provenance, provenance):
        if source.retrieved_at > now or session.opens_at is None or source.as_of < session.opens_at:
            return invalid("quote_outside_observation_window")
    if obs.opened_at is None or provenance.as_of < obs.opened_at:
        return invalid("quote_before_open")
    result = MonitorResult(status="checked")

    def trigger(rule: str, value: float) -> None:
        result.notices.append(
            PriceNotice(
                ticker=snapshot.ticker,
                ticket_id=ticket.id,
                rule=rule,
                bid=bid,
                as_of=provenance.as_of,
                observed_value=value,
            )
        )

    limit = ticket.limit_price
    if limit is None:
        return invalid("missing_draft_price")
    if proposal.target_bid is not None and bid >= proposal.target_bid > limit:
        trigger("target_bid", bid)
    if proposal.invalidation_bid is not None and bid <= proposal.invalidation_bid < limit:
        trigger("invalidation_bid", bid)
    rules = proposal.exit_rules
    if rules and session.session_date and session.opens_at:
        for level in sorted(set(rules.scale_out_bids)):
            if bid >= level > limit:
                trigger(f"scale_out_bid_{level}", bid)
        if rules.expiry_days is not None and option:
            days = (option.expiry - session.session_date).days
            if 0 <= days <= rules.expiry_days:
                trigger("days_to_expiry", days)
        if rules.earnings_days is not None:
            if (
                obs.next_earnings is None
                or obs.earnings_as_of is None
                or obs.earnings_as_of > now
                or obs.earnings_as_of < session.opens_at
                or obs.next_earnings < session.session_date
            ):
                result.reasons.append("missing_or_stale_earnings")
            else:
                days = (obs.next_earnings - session.session_date).days
                if days <= rules.earnings_days:
                    trigger("days_to_earnings", days)
        if rules.premium_loss_fraction is not None and option:
            if entry.price is None:
                result.reasons.append("missing_entry_premium")
            elif Decimal(str(bid)) <= Decimal(str(entry.price)) * (
                1 - Decimal(str(rules.premium_loss_fraction))
            ):
                trigger("premium_loss_fraction", 1 - bid / entry.price)
        if rules.absolute_iv_change is not None and option:
            if iv is None or entry.iv is None:
                result.reasons.append("missing_iv")
            elif abs(Decimal(str(iv)) - Decimal(str(entry.iv))) >= Decimal(
                str(rules.absolute_iv_change)
            ):
                trigger("absolute_iv_change", abs(iv - entry.iv))
    return result, provenance.as_of


def _transition(
    conn: sqlite3.Connection,
    store: Store,
    obs: PriceObservation,
    now: datetime,
    validation: MarketDataValidationConfig,
) -> MonitorResult:
    def invalid(reason: str) -> MonitorResult:
        return MonitorResult(status="invalid", reasons=[reason])

    if obs.position_state == "not_placed":
        return MonitorResult(status="skipped", reasons=["not_placed"])
    if obs.opened_at is None or obs.opened_at > now:
        return invalid("invalid_open_time")
    key = (obs.ticket_hash, _utc(obs.opened_at))
    row = conn.execute(
        "SELECT baseline,closed_at,last_at,last_digest FROM monitored_position "
        "WHERE ticket_hash=? AND opened_at=?",
        key,
    ).fetchone()
    if obs.position_state == "closed":
        if (
            row is None
            or not conn.execute(
                "SELECT 1 FROM ticket WHERE id=? AND content_hash=?",
                (obs.ticket_id, obs.ticket_hash),
            ).fetchone()
        ):
            return invalid("unknown_position")
        if obs.closed_at is None or not obs.opened_at <= obs.closed_at <= now:
            return invalid("invalid_close_time")
        closed = _utc(obs.closed_at)
        if (row[1] and row[1] != closed) or (row[2] and closed < row[2]):
            return invalid("conflicting_close")
        conn.execute(
            "UPDATE monitored_position SET closed_at=? WHERE ticket_hash=? AND opened_at=?",
            (closed, *key),
        )
        return MonitorResult(status="closed")
    ticket = next((t for t in store.reviewed_tickets() if t.id == obs.ticket_id), None)
    if (
        ticket is None
        or ticket.content_hash() != obs.ticket_hash
        or ticket.decision.outcome not in {"proceed", "proceed_modified"}
        or obs.opened_at < ticket.created_at
    ):
        return invalid("unreviewed_or_mismatched_ticket")
    if ticket.decision.vertical_comparison:
        return invalid("vertical_position_monitor_unavailable")
    if row and row[1]:
        return MonitorResult(status="skipped", reasons=["position_closed"])
    entry = obs.entry or EntryBaseline()
    if row:
        saved = EntryBaseline.model_validate_json(row[0])
        if obs.entry is not None and saved != entry:
            return invalid("entry_baseline_changed")
        entry = saved
    else:
        option = ticket.decision.option_comparison
        rules = option.exit_rules if option else None
        if rules and rules.premium_loss_fraction is not None and entry.price is None:
            return invalid("missing_entry_premium")
        if rules and rules.absolute_iv_change is not None and entry.iv is None:
            return invalid("missing_entry_iv")
        other = conn.execute(
            "SELECT 1 FROM monitored_position WHERE ticket_hash=? "
            "AND (closed_at IS NULL OR closed_at>=?)",
            key,
        ).fetchone()
        if other:
            return invalid("overlapping_position")
        conn.execute(
            "INSERT INTO monitored_position(ticket_hash,opened_at,baseline) VALUES(?,?,?)",
            (*key, entry.model_dump_json()),
        )
    if obs.snapshot is None:
        return MonitorResult(status="checked", reasons=["manual_open_recorded"])
    result, observed = _evaluate(ticket, obs, now, entry, validation)
    if observed is None:
        return result
    stamp = _utc(observed)
    option = ticket.decision.option_comparison
    quote = (
        next(q for q in obs.snapshot.option_chain if q.contract_symbol == option.contract_symbol)
        if option
        else obs.snapshot.underlying
    )
    values = (
        quote.bid,
        quote.ask,
        getattr(quote, "implied_volatility", None),
        obs.next_earnings,
        _utc(obs.earnings_as_of) if obs.earnings_as_of else None,
    )
    digest = hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()
    if row and row[2]:
        if stamp < row[2]:
            return invalid("out_of_order_quote")
        if stamp == row[2]:
            if digest != row[3]:
                return invalid("conflicting_quote")
            return MonitorResult(status="duplicate", reasons=result.reasons)
    conn.execute(
        "UPDATE monitored_position SET last_at=?,last_digest=? WHERE ticket_hash=? AND opened_at=?",
        (stamp, digest, *key),
    )
    fresh = []
    for notice in result.notices:
        nid = hashlib.sha256(f"{key[0]}|{key[1]}|{notice.rule}".encode()).hexdigest()
        # Legacy notices lacked an open ID. Their quote time binds them to an
        # episode only when the quote falls inside that episode.
        legacy_id = hashlib.sha256(f"{key[0]}|{notice.rule}".encode()).hexdigest()
        legacy = conn.execute(
            "SELECT body FROM record WHERE kind='price_notice' AND id=?", (legacy_id,)
        ).fetchone()
        if legacy and PriceNotice.model_validate_json(legacy[0]).as_of >= obs.opened_at:
            continue
        if conn.execute(
            "INSERT OR IGNORE INTO record(kind,id,body,created_at) VALUES('price_notice',?,?,?)",
            (nid, notice.model_dump_json(), _utc(now)),
        ).rowcount:
            conn.execute(
                "INSERT INTO audit_event(at,kind,payload) VALUES(?,'price_notice',?)",
                (_utc(now), notice.model_dump_json()),
            )
            fresh.append(notice)
    result.notices = fresh
    return result


def check_position(
    store: Store,
    journal: Path,
    observation: PriceObservation,
    now: datetime,
    validation: MarketDataValidationConfig,
) -> MonitorResult:
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        result = _transition(conn, store, observation, now, validation)
        payload = {
            "ticket_id": observation.ticket_id,
            "ticket_hash": observation.ticket_hash,
            "opened_at": observation.opened_at,
            "status": result.status,
            "reasons": result.reasons,
        }
        conn.execute(
            "INSERT INTO audit_event(at,kind,payload) VALUES(?,'monitor_health',?)",
            (_utc(now), json.dumps(payload, default=str)),
        )
    _project(store, journal)
    return result


def monitor_price(
    store: Store,
    journal: Path,
    observation: PriceObservation,
    now: datetime,
    validation: MarketDataValidationConfig,
) -> PriceNotice | None:
    result = check_position(store, journal, observation, now, validation)
    return next(iter(result.notices), None)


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
