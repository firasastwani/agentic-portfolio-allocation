"""SQLite store for tickets, approvals, and the append-only audit log (plan section 18)."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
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

    def put_record(self, kind: str, record_id: str, record: BaseModel) -> None:
        """Persist an intermediate record (thesis, objection, decision, ...) by id."""
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO record (kind, id, body, created_at) VALUES (?, ?, ?, ?)",
                (kind, record_id, record.model_dump_json(), _now()),
            )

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

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        with self._connect() as conn:
            row = conn.execute("SELECT body FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
        return Ticket.model_validate_json(row[0]) if row else None

    def record_approval(
        self,
        ticket: Ticket,
        decision: ApprovalDecision,
        expires_at: datetime | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO approval (ticket_id, content_hash, decision, decided_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    ticket.id,
                    ticket.content_hash(),
                    decision,
                    _now(),
                    expires_at.isoformat() if expires_at else None,
                ),
            )

    def latest_approval(self, ticket_id: str) -> ApprovalDecision | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT decision FROM approval WHERE ticket_id = ? ORDER BY id DESC LIMIT 1",
                (ticket_id,),
            ).fetchone()
        return row[0] if row else None
