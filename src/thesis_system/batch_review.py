"""On-demand and session-aligned scheduled review of recorded open positions."""

import hashlib
import json
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, HttpUrl

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.market import MarketSnapshot
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.monitor import MonitorResult, PriceObservation, _project, _transition, _utc
from thesis_system.storage import Store


class EarningsDate(BaseModel):
    ticker: str
    event_date: date
    as_of: AwareDatetime
    source_url: HttpUrl


class BatchResult(BaseModel):
    status: Literal["complete", "outside_regular_session", "already_reviewed"]
    at: AwareDatetime
    results: dict[str, MonitorResult] = {}


def _read_observation(
    path: Path,
    ticket_id: str,
    digest: str,
    opened_at: datetime,
) -> tuple[PriceObservation, EarningsDate | None, list[str]]:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("Expected a snapshot envelope")
    snapshot = MarketSnapshot.model_validate(data.get("snapshot"))
    earnings = None
    reasons = []
    if data.get("earnings") is not None:
        try:
            earnings = EarningsDate.model_validate(data["earnings"])
            if earnings.ticker != snapshot.ticker:
                raise ValueError("Ticker mismatch")
        except ValueError:
            earnings = None
            reasons.append("invalid_earnings_source")
    return (
        PriceObservation(
            ticket_id=ticket_id,
            ticket_hash=digest,
            opened_at=opened_at,
            position_state="manual_open",
            snapshot=snapshot,
            next_earnings=earnings.event_date if earnings else None,
            earnings_as_of=earnings.as_of if earnings else None,
        ),
        earnings,
        reasons,
    )


def _project_health(store: Store, journal: Path) -> None:
    directory = journal / "monitor"
    with store._connect() as conn:
        runs = conn.execute("SELECT id,body FROM record WHERE kind='monitor_batch'").fetchall()
    for key, body in runs:
        path = directory / f"{key}.md"
        if path.exists():
            continue
        result = BatchResult.model_validate_json(body)
        lines = [
            f"# Monitor ran at {result.at.isoformat()}",
            f"Open positions: {len(result.results)}",
        ]
        for ticket_id, check in result.results.items():
            lines.append(
                f"- {ticket_id}: {check.status}; {', '.join(check.reasons) or 'no issues'}"
            )
        directory.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
        Path(stream.name).replace(path)


def review_positions(
    store: Store,
    workspace: Path,
    validation: MarketDataValidationConfig,
    clock: Callable[[], datetime],
    *,
    scheduled: bool,
) -> BatchResult:
    now = clock()
    session = UsEquityMarketCalendar().session_at(now.replace(second=0, microsecond=0))
    journal = workspace / "journal"
    if scheduled and (not session.market_is_open or session.opens_at is None):
        _project(store, journal)
        _project_health(store, journal)
        return BatchResult(status="outside_regular_session", at=now)
    if scheduled and session.opens_at is not None:
        window = (now - session.opens_at) // timedelta(minutes=15)
        slot = session.opens_at + window * timedelta(minutes=15)
        key = hashlib.sha256(_utc(slot).encode()).hexdigest()
    else:
        key = uuid4().hex
    result = BatchResult(status="complete", at=now)
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM record WHERE kind='monitor_batch' AND id=?", (key,)
        ).fetchone():
            result.status = "already_reviewed"
        else:
            rows = conn.execute(
                "SELECT t.id,p.ticket_hash,p.opened_at FROM monitored_position p "
                "JOIN ticket t ON t.content_hash=p.ticket_hash "
                "WHERE p.closed_at IS NULL ORDER BY t.id"
            ).fetchall()
            for ticket_id, digest, opened in rows:
                earnings = None
                try:
                    obs, earnings, reasons = _read_observation(
                        workspace / "monitor-inputs" / f"{digest}.json",
                        ticket_id,
                        digest,
                        datetime.fromisoformat(opened),
                    )
                except (ValueError, OSError):
                    check = MonitorResult(
                        status="invalid", reasons=["unreadable_or_invalid_snapshot"]
                    )
                else:
                    check = _transition(conn, store, obs, now, validation)
                    check.reasons.extend(reasons)
                result.results[ticket_id] = check
                payload = dict(
                    ticket_id=ticket_id,
                    ticket_hash=digest,
                    opened_at=opened,
                    status=check.status,
                    reasons=check.reasons,
                    run_id=key,
                    earnings=earnings.model_dump(mode="json") if earnings else None,
                )
                conn.execute(
                    "INSERT INTO audit_event(at,kind,payload) VALUES(?,'monitor_health',?)",
                    (_utc(now), json.dumps(payload)),
                )
            conn.execute(
                "INSERT INTO record(kind,id,body,created_at) VALUES('monitor_batch',?,?,?)",
                (key, result.model_dump_json(), _utc(now)),
            )
            conn.execute(
                "INSERT INTO audit_event(at,kind,payload) VALUES(?,'monitor_batch',?)",
                (_utc(now), json.dumps(dict(run_id=key, scheduled=scheduled, positions=len(rows)))),
            )
    _project(store, journal)
    _project_health(store, journal)
    return result
