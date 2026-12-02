import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, LLMResult
from textual.widgets import Input, RichLog

from tests.conftest import REPO_ROOT
from thesis_system.agents.thesis_parser import LangChainThesisParser
from thesis_system.chat_session import ChatHistory, RequestUsage
from thesis_system.config import Settings, load_app_config
from thesis_system.replay import ReplayCase
from thesis_system.tui import ThesisApp


def test_provider_chunks_and_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []

    class RecordedModel:
        def stream(self, messages: object) -> Iterator[AIMessageChunk]:
            yield AIMessageChunk(
                content=[
                    {"type": "reasoning", "text": "private"},
                    {"type": "text", "text": "First"},
                ]
            )
            assert seen == ["First"]
            yield AIMessageChunk(content=" second")

    monkeypatch.setattr("thesis_system.agents.thesis_parser.chat_model", lambda *_: RecordedModel())
    models = load_app_config(REPO_ROOT / "config/app.toml").models
    parser = LangChainThesisParser(models, seen.append)
    assert parser.assemble("recorded dialogue") == "First second"
    assert seen == ["First", " second", None]

    def stop(delta: str | None) -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        LangChainThesisParser(models, stop).assemble("cancel")


def test_usage_isolated_and_idempotent(tmp_path: Path) -> None:
    history = ChatHistory(tmp_path / "chat.db")
    callback = RequestUsage(history, "one")
    request = uuid4()
    result = LLMResult(
        generations=[
            [
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        usage_metadata={
                            "input_tokens": 7,
                            "output_tokens": 3,
                            "total_tokens": 10,
                            "input_token_details": {"cache_read": 0},
                        },
                    )
                )
            ]
        ]
    )
    for _ in range(2):
        callback.on_llm_end(result, run_id=request)
    reopened = ChatHistory(history.path)
    assert reopened.usage("one") == "input 7 · output 3 · cached 0"
    assert reopened.usage("two") == "Usage unreported"


def test_resume_clarification_in_small_terminal(tmp_path: Path) -> None:
    settings = Settings(tmp_path, REPO_ROOT / "config/risk.toml", REPO_ROOT / "config/app.toml")
    replay = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/thin_chain.json").read_bytes()
    )

    async def scenario() -> None:
        app = ThesisApp(settings, replay=replay)
        async with app.run_test(size=(44, 14)) as pilot:
            app.query_one(Input).value = "Which horizon?"
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            await pilot.pause()
            session = app.history.sessions()[0][0]
        reopened = ThesisApp(settings, replay=replay)
        async with reopened.run_test(size=(44, 14)) as pilot:
            await pilot.press("ctrl+r", "enter")
            await pilot.pause()
            assert reopened._pending_thread == session
            reopened.query_one(Input).value = "Three months."
            await pilot.press("enter")
            await reopened.workers.wait_for_complete()
            await pilot.pause()
            state = reopened.graph.get_state({"configurable": {"thread_id": session}})
            assert state.values["dialogue"][-1][-1] == "Three months."
            assert not state.values["claims_confirmed"]
            assert "ticket_id" not in state.values
            await pilot.press("ctrl+n")
            assert not reopened.query_one(RichLog).lines
            assert reopened.query_one(Input).has_focus

    asyncio.run(scenario())


def test_cancel_visible_draft_and_retry(tmp_path: Path) -> None:
    from dataclasses import replace
    from threading import Event

    from thesis_system.agents.thesis_parser import ThesisParse

    settings = Settings(tmp_path, REPO_ROOT / "config/risk.toml", REPO_ROOT / "config/app.toml")
    replay = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/thin_chain.json").read_bytes()
    )
    app = ThesisApp(settings, replay=replay)
    started, release = Event(), Event()
    fixture_parser = app.context.thesis_parser
    assert fixture_parser is not None

    class Parser:
        model_name = "recorded"

        def assemble(self, dialogue: str) -> str:
            assert "One quarter" in dialogue
            app._on_delta("First fragment")
            started.set()
            assert release.wait(5)
            app._on_delta(" next fragment")
            app._on_delta(None)
            return replay.raw_thesis

        def parse(self, text: str) -> ThesisParse:
            assert fixture_parser is not None
            return fixture_parser.parse(text)

    app.context = replace(app.context, thesis_parser=Parser())

    async def scenario() -> None:
        async with app.run_test() as pilot:

            async def send(text: str) -> None:
                app.query_one(Input).value = text
                await pilot.press("enter")

            await send("A thesis needing more detail")
            await app.workers.wait_for_complete()
            await send("One quarter")
            assert await asyncio.to_thread(started.wait, 4)
            await pilot.press("escape")
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            session = app.history.sessions()[0][0]
            history = "\n".join(app.history.transcript(session))
            assert "Draft cancelled" in history
            assert "First fragment" not in history
            await send("/retry")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app._can_confirm
            assert app._pending_thread == session
            await send("/edit")
            assert app.query_one(Input).value == "edit " + replay.raw_thesis
            assert (
                "ticket_id"
                not in app.graph.get_state({"configurable": {"thread_id": session}}).values
            )

    asyncio.run(scenario())
