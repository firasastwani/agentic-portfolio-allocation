"""Public transcript and provider-reported token usage scoped to a graph thread."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult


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

    def append(self, session: str, body: str, turn_id: str | None = None) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO chat_turn(session, body, turn_id) VALUES (?, ?, ?)",
                (session, body, turn_id),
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
