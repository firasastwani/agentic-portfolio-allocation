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

    def append(self, session: str, body: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO chat_turn(session, body) VALUES (?, ?)", (session, body))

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
            totals = db.execute(
                "SELECT sum(input),sum(output),sum(cached),sum(reasoning) FROM chat_usage "
                "WHERE session=?",
                (session,),
            ).fetchone()
        return (
            " · ".join(
                f"{name} {value:,}"
                for name, value in zip(
                    ("input", "output", "cached", "reasoning"), totals, strict=True
                )
                if value is not None
            )
            or "Usage unreported"
        )


class RequestUsage(BaseCallbackHandler):
    def __init__(
        self, history: ChatHistory, session: str, stage: Callable[[str], None] | None = None
    ) -> None:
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
        for group in response.generations:
            for output in group:
                if not isinstance(output, ChatGeneration) or not isinstance(
                    output.message, AIMessage
                ):
                    continue
                usage = output.message.usage_metadata
                if usage:
                    with closing(sqlite3.connect(self.history.path)) as db, db:
                        db.execute(
                            "INSERT OR IGNORE INTO chat_usage VALUES (?,?,?,?,?,?)",
                            (
                                self.session,
                                str(run_id),
                                usage.get("input_tokens"),
                                usage.get("output_tokens"),
                                usage.get("input_token_details", {}).get("cache_read"),
                                usage.get("output_token_details", {}).get("reasoning"),
                            ),
                        )
                    return
