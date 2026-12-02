"""Durable chat sessions, transcript cells, and provider usage.

``ChatHistory`` deliberately retains its original small API because the graph and
the first-generation TUI use it directly.  The typed session APIs below are the
new source of truth for the Codex-style workspace UI; legacy rows are migrated
on open and each legacy append is mirrored into a typed message.
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

MessageRole = Literal["user", "assistant", "system"]
MessageKind = Literal[
    "user",
    "assistant",
    "stage",
    "notice",
    "review_notebook",
    "error",
    "approval_request",
    "system",
]


@dataclass(frozen=True)
class ChatSession:
    """Persisted metadata used by the resume picker and chat lifecycle actions."""

    id: str
    scope: str
    title: str
    created_at: str
    updated_at: str
    status: str
    draft: str
    parent_session_id: str | None = None
    forked_from_message_id: int | None = None
    archived_at: str | None = None
    deleted_at: str | None = None


@dataclass(frozen=True)
class ChatMessage:
    """One durable, renderable conversation cell."""

    id: int
    session_id: str
    sequence: int
    role: MessageRole
    kind: MessageKind
    body: str
    created_at: str
    turn_id: str | None = None
    checkpoint_id: str | None = None
    metadata_json: str = "{}"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _title(body: str) -> str:
    """A useful fallback title until the user explicitly names a session."""
    first = body.removeprefix("> ").splitlines()[0].strip() if body else "New chat"
    return first[:64] or "New chat"


_WORKSPACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_session (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    draft TEXT NOT NULL DEFAULT '',
    parent_session_id TEXT REFERENCES chat_session(id),
    forked_from_message_id INTEGER,
    archived_at TEXT,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS chat_session_recent
ON chat_session(deleted_at, archived_at, updated_at DESC);
CREATE INDEX IF NOT EXISTS chat_session_scope_recent
ON chat_session(scope, deleted_at, archived_at, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_message (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_session(id),
    sequence INTEGER NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    turn_id TEXT,
    checkpoint_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    legacy_turn_id INTEGER,
    UNIQUE(session_id, sequence),
    UNIQUE(session_id, legacy_turn_id)
);
CREATE INDEX IF NOT EXISTS chat_message_session_sequence
ON chat_message(session_id, sequence);
CREATE TABLE IF NOT EXISTS chat_command_history (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_session(id),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_command_history_session
ON chat_command_history(session_id, id DESC);
"""


class ChatHistory:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chat_turn (
                    id INTEGER PRIMARY KEY, session TEXT NOT NULL, body TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS chat_session_turn ON chat_turn(session,id);
                CREATE TABLE IF NOT EXISTS chat_usage (
                    session TEXT NOT NULL, request TEXT NOT NULL,
                    input INTEGER, output INTEGER, cached INTEGER, reasoning INTEGER,
                    PRIMARY KEY(session, request)
                );
            """)
            with db:
                db.execute("BEGIN IMMEDIATE")
                for table in ("chat_turn", "chat_usage"):
                    columns = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                    if "turn_id" not in columns:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN turn_id TEXT")
                db.executescript(_WORKSPACE_SCHEMA)
                self._migrate_legacy(db)

    @staticmethod
    def _migrate_legacy(db: sqlite3.Connection) -> None:
        """Backfill typed records without changing old transcript/usage rows."""
        now = _now()
        db.execute(
            """
            INSERT INTO chat_session(id, scope, title, created_at, updated_at)
            SELECT t.session, '', substr((SELECT body FROM chat_turn first
                WHERE first.session=t.session ORDER BY id LIMIT 1), 1, 64), ?, ?
            FROM chat_turn t GROUP BY t.session
            ON CONFLICT(id) DO NOTHING
            """,
            (now, now),
        )
        legacy_titles = db.execute(
            """
            SELECT t.session, t.body FROM chat_turn t
            WHERE t.id=(SELECT min(first.id) FROM chat_turn first WHERE first.session=t.session)
            """
        ).fetchall()
        for session_id, body in legacy_titles:
            db.execute(
                "UPDATE chat_session SET title=? WHERE id=? AND (title='' OR title LIKE '> %')",
                (_title(str(body)), session_id),
            )
        db.execute(
            """
            INSERT INTO chat_message(
                session_id, sequence, role, kind, body, created_at, turn_id, legacy_turn_id
            )
            SELECT session, id, 'system', 'system', body, ?, turn_id, id
            FROM chat_turn
            WHERE 1
            ON CONFLICT(session_id, legacy_turn_id) DO NOTHING
            """,
            (now,),
        )

    @staticmethod
    def _ensure_session(db: sqlite3.Connection, session: str, *, scope: str = "") -> None:
        now = _now()
        db.execute(
            """
            INSERT INTO chat_session(id, scope, title, created_at, updated_at)
            VALUES (?, ?, 'New chat', ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (session, scope, now, now),
        )

    def create_session(
        self,
        session_id: str,
        *,
        scope: str = "",
        title: str | None = None,
        parent_session_id: str | None = None,
        forked_from_message_id: int | None = None,
    ) -> ChatSession:
        now = _now()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """
                INSERT INTO chat_session(
                    id, scope, title, created_at, updated_at, parent_session_id,
                    forked_from_message_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    scope,
                    title or "New chat",
                    now,
                    now,
                    parent_session_id,
                    forked_from_message_id,
                ),
            )
        return self.get_session(session_id)

    def get_session(self, session_id: str, *, include_deleted: bool = False) -> ChatSession:
        query = "SELECT * FROM chat_session WHERE id=?"
        args: tuple[str, ...] = (session_id,)
        if not include_deleted:
            query += " AND deleted_at IS NULL"
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(query, args).fetchone()
        if row is None:
            raise KeyError(session_id)
        return self._session_from_row(row)

    @staticmethod
    def _session_from_row(row: tuple[Any, ...]) -> ChatSession:
        return ChatSession(
            id=str(row[0]),
            scope=str(row[1]),
            title=str(row[2]),
            created_at=str(row[3]),
            updated_at=str(row[4]),
            status=str(row[5]),
            draft=str(row[6]),
            parent_session_id=row[7],
            forked_from_message_id=row[8],
            archived_at=row[9],
            deleted_at=row[10],
        )

    def list_sessions(
        self,
        *,
        scope: str | None = None,
        query: str = "",
        include_archived: bool = False,
        include_deleted: bool = False,
    ) -> list[ChatSession]:
        clauses = [] if include_deleted else ["deleted_at IS NULL"]
        args: list[str] = []
        if not include_archived:
            clauses.append("archived_at IS NULL")
        if scope is not None:
            clauses.append("scope=?")
            args.append(scope)
        if query:
            clauses.append(
                "(title LIKE ? OR EXISTS (SELECT 1 FROM chat_message m "
                "WHERE m.session_id=chat_session.id AND m.body LIKE ?))"
            )
            args.extend([f"%{query}%", f"%{query}%"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT * FROM chat_session" + where + " ORDER BY updated_at DESC, id DESC", args
            ).fetchall()
        return [self._session_from_row(row) for row in rows]

    def rename_session(self, session_id: str, title: str) -> None:
        cleaned = title.strip()
        if not cleaned:
            raise ValueError("A chat title cannot be empty")
        with closing(sqlite3.connect(self.path)) as db, db:
            if (
                db.execute(
                    "UPDATE chat_session SET title=?, updated_at=? "
                    "WHERE id=? AND deleted_at IS NULL",
                    (cleaned[:120], _now(), session_id),
                ).rowcount
                != 1
            ):
                raise KeyError(session_id)

    def save_draft(self, session_id: str, draft: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            self._ensure_session(db, session_id)
            db.execute(
                "UPDATE chat_session SET draft=?, updated_at=? WHERE id=?",
                (draft, _now(), session_id),
            )

    def archive_session(self, session_id: str) -> None:
        self._set_lifecycle(session_id, "archived_at", _now())

    def restore_session(self, session_id: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            if (
                db.execute(
                    "UPDATE chat_session SET archived_at=NULL, deleted_at=NULL, updated_at=? "
                    "WHERE id=?",
                    (_now(), session_id),
                ).rowcount
                != 1
            ):
                raise KeyError(session_id)

    def delete_session(self, session_id: str) -> None:
        self._set_lifecycle(session_id, "deleted_at", _now())

    def _set_lifecycle(
        self, session_id: str, field: Literal["archived_at", "deleted_at"], value: str
    ) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            if (
                db.execute(
                    f"UPDATE chat_session SET {field}=?, updated_at=? WHERE id=?",
                    (value, _now(), session_id),
                ).rowcount
                != 1
            ):
                raise KeyError(session_id)

    def append_message(
        self,
        session_id: str,
        body: str,
        *,
        role: MessageRole = "system",
        kind: MessageKind = "system",
        turn_id: str | None = None,
        checkpoint_id: str | None = None,
        metadata_json: str = "{}",
    ) -> ChatMessage:
        now = _now()
        with closing(sqlite3.connect(self.path)) as db, db:
            self._ensure_session(db, session_id)
            sequence = db.execute(
                "SELECT coalesce(max(sequence), 0)+1 FROM chat_message WHERE session_id=?",
                (session_id,),
            ).fetchone()[0]
            cursor = db.execute(
                """
                INSERT INTO chat_message(
                    session_id, sequence, role, kind, body, created_at, turn_id,
                    checkpoint_id, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    sequence,
                    role,
                    kind,
                    body,
                    now,
                    turn_id,
                    checkpoint_id,
                    metadata_json,
                ),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("chat message insert did not return an id")
            db.execute("UPDATE chat_session SET updated_at=? WHERE id=?", (now, session_id))
        return ChatMessage(
            cursor.lastrowid,
            session_id,
            sequence,
            role,
            kind,
            body,
            now,
            turn_id,
            checkpoint_id,
            metadata_json,
        )

    def messages(self, session_id: str) -> list[ChatMessage]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT id,session_id,sequence,role,kind,body,created_at,turn_id,checkpoint_id,"
                "metadata_json FROM chat_message WHERE session_id=? ORDER BY sequence",
                (session_id,),
            ).fetchall()
        return [ChatMessage(*row) for row in rows]

    def append(
        self,
        session: str,
        body: str,
        turn_id: str | None = None,
        *,
        role: MessageRole = "system",
        kind: MessageKind = "system",
        checkpoint_id: str | None = None,
    ) -> ChatMessage:
        """Append a legacy transcript line and its typed workspace cell.

        The legacy table remains the compatibility source for existing exports
        and replay restoration.  New callers should supply role/kind so the
        workspace can render a meaningful cell without a second write.
        """
        with closing(sqlite3.connect(self.path)) as db, db:
            self._ensure_session(db, session)
            cursor = db.execute(
                "INSERT INTO chat_turn(session, body, turn_id) VALUES (?, ?, ?)",
                (session, body, turn_id),
            )
            row = db.execute("SELECT title FROM chat_session WHERE id=?", (session,)).fetchone()
            if row and row[0] == "New chat":
                db.execute("UPDATE chat_session SET title=? WHERE id=?", (_title(body), session))
            sequence = db.execute(
                "SELECT coalesce(max(sequence), 0)+1 FROM chat_message WHERE session_id=?",
                (session,),
            ).fetchone()[0]
            created_at = _now()
            typed = db.execute(
                """
                INSERT INTO chat_message(
                    session_id,sequence,role,kind,body,created_at,turn_id,checkpoint_id,legacy_turn_id
                )
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    session,
                    sequence,
                    role,
                    kind,
                    body,
                    created_at,
                    turn_id,
                    checkpoint_id,
                    cursor.lastrowid,
                ),
            )
            if typed.lastrowid is None:
                raise RuntimeError("chat message insert did not return an id")
            db.execute("UPDATE chat_session SET updated_at=? WHERE id=?", (_now(), session))
        return ChatMessage(
            typed.lastrowid,
            session,
            sequence,
            role,
            kind,
            body,
            created_at,
            turn_id,
            checkpoint_id,
        )

    def transcript(self, session: str) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT body FROM chat_turn WHERE session=? ORDER BY id", (session,)
                )
            ]

    def sessions(self) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self.path)) as db:
            return list(
                db.execute("""
                SELECT session, (SELECT substr(body,1,64) FROM chat_turn AS first
                WHERE first.session=t.session ORDER BY id LIMIT 1)
                FROM chat_turn AS t GROUP BY session ORDER BY max(id) DESC
            """)
            )

    def usage(self, session: str) -> str:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT count(*),sum(input),sum(output),sum(cached),sum(reasoning),"
                "count(input),count(output),count(cached),count(reasoning),"
                "count(CASE WHEN coalesce(input,output,cached,reasoning) IS NULL THEN 1 END) "
                "FROM chat_usage WHERE session=?",
                (session,),
            ).fetchone()
        requests = row[0]
        if not requests:
            return "Usage unreported"
        fields = []
        for name, total, reported in zip(
            ("input", "output", "cached", "reasoning"), row[1:5], row[5:9], strict=True
        ):
            if reported:
                suffix = f" ({reported}/{requests} reported)" if reported < requests else ""
                fields.append(f"{name} {total:,}{suffix}")
        if row[9]:
            fields.append(f"{row[9]}/{requests} requests unreported")
        return " · ".join(fields)


class RequestUsage(BaseCallbackHandler):
    def __init__(
        self,
        history: ChatHistory,
        session: str,
        stage: Callable[[str], None] | None = None,
        *,
        turn_id: str | None = None,
    ) -> None:
        self.turn_id = turn_id
        self.history = history
        self.session = session
        self.stage = stage

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        *,
        run_id: UUID,
        **kwargs: Any,
    ) -> None:
        name = kwargs.get("name")
        stages = {
            "parse_thesis": "Parsing thesis…",
            "preflight": "Checking eligibility…",
            "research": "Reviewing evidence…",
            "macro": "Checking macro context…",
            "quant": "Calculating…",
            "critic": "Checking objections…",
            "decision": "Reviewing decision…",
            "assemble_ticket": "Preparing ticket…",
        }
        if self.stage and name in stages:
            self.stage(stages[name])

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        usage = next(
            (
                output.message.usage_metadata
                for group in response.generations
                for output in group
                if isinstance(output, ChatGeneration)
                and isinstance(output.message, AIMessage)
                and output.message.usage_metadata
            ),
            None,
        )
        with closing(sqlite3.connect(self.history.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO chat_usage(session,request,input,output,cached,reasoning,"
                "turn_id) VALUES (?,?,?,?,?,?,?)",
                (
                    self.session,
                    str(run_id),
                    usage.get("input_tokens") if usage else None,
                    usage.get("output_tokens") if usage else None,
                    usage.get("input_token_details", {}).get("cache_read") if usage else None,
                    usage.get("output_token_details", {}).get("reasoning") if usage else None,
                    self.turn_id,
                ),
            )
