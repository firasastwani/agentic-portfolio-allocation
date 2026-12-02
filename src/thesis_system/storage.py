"""SQLite store for tickets, approvals, and the append-only audit log (plan section 18)."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from thesis_system.domain.ticket import Ticket

ApprovalDecision = Literal["approved", "rejected"]
M = TypeVar("M", bound=BaseModel)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS record (
    kind TEXT NOT NULL,
    id TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);

CREATE TABLE IF NOT EXISTS monitored_position (
    ticket_hash TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    baseline TEXT NOT NULL,
    closed_at TEXT,
    last_at TEXT,
    last_digest TEXT,
    PRIMARY KEY(ticket_hash, opened_at)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_position
ON monitored_position(ticket_hash) WHERE closed_at IS NULL;

CREATE TABLE IF NOT EXISTS ticket (
    id TEXT PRIMARY KEY,
    thesis_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval (
    id INTEGER PRIMARY KEY,
    ticket_id TEXT NOT NULL REFERENCES ticket(id),
    content_hash TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    decided_at TEXT NOT NULL,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_event (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_event_no_update BEFORE UPDATE ON audit_event
BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END;

CREATE UNIQUE INDEX IF NOT EXISTS due_review_once
ON audit_event(json_extract(payload, '$.notice_id')) WHERE kind = 'review_due';

CREATE TRIGGER IF NOT EXISTS audit_event_no_delete BEFORE DELETE ON audit_event
BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END;
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        self._path = path
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def audit(self, kind: str, payload: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO audit_event (at, kind, payload) VALUES (?, ?, ?)",
                (_now(), kind, json.dumps(payload, default=str)),
            )

    def reviewed_tickets(self) -> list[Ticket]:
        with self._connect() as conn:
            rows = conn.execute("""
                SELECT t.body FROM ticket t JOIN approval a ON a.ticket_id=t.id
                WHERE a.id=(SELECT max(id) FROM approval WHERE ticket_id=t.id)
                  AND a.content_hash=t.content_hash AND a.decision='approved'
                ORDER BY t.id
            """).fetchall()
        return [Ticket.model_validate_json(row[0]) for row in rows]

    def promotion_evidence(
        self, tool_id: str, version: int, content_hash: str, *, verticals: bool = False
    ) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT json_extract(payload,'$.gate_evidence_hash') FROM audit_event
                WHERE kind='tool_promoted' AND json_extract(payload,'$.tool_id')=?
                  AND json_extract(payload,'$.version')=?
                  AND json_extract(payload,'$.content_hash')=?
                  AND (?=0 OR json_extract(payload,'$.verified_verticals')=1)
                ORDER BY id DESC LIMIT 1
            """,
                (tool_id, version, content_hash, verticals),
            ).fetchone()
        return str(row[0]) if row and row[0] else None

    def verified_quant_result(self, result_id: str, digest: str) -> bool:
        with self._connect() as conn:
            return (
                conn.execute(
                    """SELECT 1 FROM audit_event WHERE kind='quant_completed'
                   AND json_extract(payload,'$.quant_result_id')=?
                   AND json_extract(payload,'$.result_hash')=? LIMIT 1""",
                    (result_id, digest),
                ).fetchone()
                is not None
            )

    def record_due_review(self, notice_id: str, ticket_id: str, due: str, rule: str) -> bool:
        payload = json.dumps(dict(notice_id=notice_id, ticket_id=ticket_id, due=due, rule=rule))
        with self._connect() as conn:
            return (
                conn.execute(
                    "INSERT OR IGNORE INTO audit_event(at,kind,payload) VALUES(?,'review_due',?)",
                    (_now(), payload),
                ).rowcount
                == 1
            )

    def put_record(self, kind: str, record_id: str, record: BaseModel) -> None:
        """Persist an intermediate record (thesis, objection, decision, ...) by id."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO record (kind, id, body, created_at) VALUES (?, ?, ?, ?)",
                (kind, record_id, record.model_dump_json(), _now()),
            )

    def next_generalization_id(self, attempts: int) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id FROM record WHERE kind='generalization_task'
                AND (json_extract(body,'$.status') IN ('queued','running') OR
                    (json_extract(body,'$.status')='failed'
                     AND coalesce(json_extract(body,'$.attempts'),0) < ?))
                ORDER BY CASE json_extract(body,'$.status') WHEN 'running' THEN 0
                    WHEN 'queued' THEN 1 ELSE 2 END, created_at,id LIMIT 1
            """,
                (attempts,),
            ).fetchone()
        return str(row[0]) if row else None

    def update_generalization(
        self, task_id: str, record: BaseModel, event: str, payload: dict[str, Any]
    ) -> None:
        with self._connect() as conn:
            if (
                conn.execute(
                    "UPDATE record SET body=? WHERE kind='generalization_task' AND id=?",
                    (record.model_dump_json(), task_id),
                ).rowcount
                != 1
            ):
                raise KeyError(task_id)
            conn.execute(
                "INSERT INTO audit_event(at,kind,payload) VALUES(?,?,?)",
                (_now(), event, json.dumps({"task_id": task_id, **payload})),
            )

    def put_record_once_with_audit(
        self, kind: str, record_id: str, record: BaseModel, event: str, payload: dict[str, Any]
    ) -> bool:
        with self._connect() as conn:
            inserted = conn.execute(
                "INSERT INTO record(kind,id,body,created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(kind,id) DO NOTHING",
                (kind, record_id, record.model_dump_json(), _now()),
            ).rowcount
            if inserted:
                conn.execute(
                    "INSERT INTO audit_event(at,kind,payload) VALUES(?,?,?)",
                    (_now(), event, json.dumps(payload)),
                )
            return bool(inserted)

    def scoped_record_body(self, kind: str, record_id: str) -> tuple[str, str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT body, created_at FROM record WHERE kind=? AND id=?", (kind, record_id)
            ).fetchone()
        if row is None:
            raise ValueError("Referenced record is missing")
        return str(row[0]), str(row[1])

    def manifest_digest(self, thesis_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT json_extract(payload,'$.digest') FROM audit_event "
                "WHERE kind='thesis_manifest' AND json_extract(payload,'$.thesis_id')=? "
                "ORDER BY id DESC LIMIT 1",
                (thesis_id,),
            ).fetchone()
        return str(row[0]) if row else None

    def get_record(self, kind: str, record_id: str, model: type[M]) -> M:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT body FROM record WHERE kind = ? AND id = ?", (kind, record_id)
            ).fetchone()
        if row is None:
            raise KeyError(f"No {kind} record with id {record_id!r}")
        return model.model_validate_json(row[0])

    def save_ticket(self, ticket: Ticket) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO ticket (id, thesis_id, content_hash, body, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    ticket.id,
                    ticket.thesis_id,
                    ticket.content_hash(),
                    ticket.model_dump_json(),
                    ticket.created_at.isoformat(),
                ),
            )

    def get_ticket(self, ticket_id: str, *, verify_hash: bool = False) -> Ticket | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT body, content_hash FROM ticket WHERE id = ?", (ticket_id,)
            ).fetchone()
        if row is None:
            return None
        ticket = Ticket.model_validate_json(row[0])
        if verify_hash and (ticket.id != ticket_id or ticket.content_hash() != row[1]):
            return None
        return ticket

    def record_approval(
        self,
        ticket: Ticket,
        decision: ApprovalDecision,
        expires_at: datetime | None = None,
        *,
        now: datetime | None = None,
    ) -> None:
        now = now or datetime.now(UTC)
        if decision == "approved" and expires_at is None:
            expires_at = now + timedelta(minutes=2)
        if expires_at is not None and (expires_at.utcoffset() is None or expires_at <= now):
            raise ValueError("Approval expiry must be an aware future instant")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT content_hash, body FROM ticket WHERE id=?", (ticket.id,)
            ).fetchone()
            if (
                row is None
                or row[0] != ticket.content_hash()
                or row[0] != Ticket.model_validate_json(row[1]).content_hash()
            ):
                raise ValueError("Approval requires the exact persisted ticket")
            if decision == "approved" and not ticket.reviewable:
                raise ValueError("Approval requires a priced proceed ticket")
            conn.execute(
                "INSERT INTO approval (ticket_id, content_hash, decision, decided_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    ticket.id,
                    ticket.content_hash(),
                    decision,
                    now.isoformat(),
                    expires_at.isoformat() if expires_at else None,
                ),
            )

    def latest_review(self, ticket_id: str) -> ApprovalDecision | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT decision FROM approval WHERE ticket_id = ? ORDER BY id DESC LIMIT 1",
                (ticket_id,),
            ).fetchone()
        return row[0] if row else None

    def latest_approval(
        self, ticket_id: str, *, now: datetime | None = None
    ) -> ApprovalDecision | None:
        now = now or datetime.now(UTC)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT a.decision,a.decided_at,a.expires_at,a.content_hash,t.content_hash,t.body "
                "FROM approval a JOIN ticket t ON t.id=a.ticket_id "
                "WHERE t.id=? ORDER BY a.id DESC LIMIT 1",
                (ticket_id,),
            ).fetchone()
        if (
            not row
            or row[3] != row[4]
            or row[4] != Ticket.model_validate_json(row[5]).content_hash()
        ):
            return None
        if row[0] == "rejected":
            return "rejected"
        if not row[2]:
            return None
        try:
            active = datetime.fromisoformat(row[1]) <= now < datetime.fromisoformat(row[2])
        except (TypeError, ValueError):
            return None
        if active:
            return "approved"
        return None
