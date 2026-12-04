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


def test_typed_session_lifecycle_draft_and_message_search(tmp_path: Path) -> None:
    history = ChatHistory(tmp_path / "chat.db")
    created = history.create_session("first", scope="replay", title="Initial thesis")
    assert created.title == "Initial thesis"
    history.save_draft("first", "unsent detail")
    message = history.append_message(
        "first",
        "Assess DEMO earnings",
        role="user",
        kind="user",
        checkpoint_id="checkpoint-1",
    )
    history.rename_session("first", "DEMO earnings")
    history.create_session(
        "child",
        scope="replay",
        parent_session_id="first",
        forked_from_message_id=message.id,
    )

    reopened = ChatHistory(history.path)
    session = reopened.get_session("first")
    assert session.title == "DEMO earnings"
    assert session.draft == "unsent detail"
    assert reopened.messages("first") == [message]
    assert [item.id for item in reopened.list_sessions(scope="replay", query="earnings")] == [
        "first"
    ]
    assert reopened.get_session("child").parent_session_id == "first"

    reopened.archive_session("first")
    assert [item.id for item in reopened.list_sessions(scope="replay")] == ["child"]
    assert {item.id for item in reopened.list_sessions(scope="replay", include_archived=True)} == {
        "child",
        "first",
    }
    reopened.delete_session("first")
    with pytest.raises(KeyError):
        reopened.get_session("first")
    assert reopened.get_session("first", include_deleted=True).deleted_at
    reopened.restore_session("first")
    assert reopened.get_session("first").archived_at is None


def test_legacy_turns_are_migrated_to_typed_messages(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    import sqlite3

    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE chat_turn "
            "(id INTEGER PRIMARY KEY, session TEXT NOT NULL, body TEXT NOT NULL)"
        )
        db.execute("INSERT INTO chat_turn(session, body) VALUES ('legacy', '> Original thesis')")

    history = ChatHistory(path)
    assert history.get_session("legacy").title == "Original thesis"
    messages = history.messages("legacy")
    assert len(messages) == 1
    assert messages[0].body == "> Original thesis"
    assert history.transcript("legacy") == ["> Original thesis"]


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


def test_partial_usage_across_restart(tmp_path: Path) -> None:
    path = tmp_path / "chat.db"
    callback = RequestUsage(ChatHistory(path), "a")
    missing = LLMResult(generations=[[ChatGeneration(message=AIMessage(content="hello"))]])
    rid = uuid4()
    for _ in range(2):
        callback.on_llm_end(missing, run_id=rid)
    reported = AIMessage(
        content="",
        usage_metadata={
            "input_tokens": 0,
            "output_tokens": 1,
            "total_tokens": 1,
        },
    )
    callback.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reported)]]), run_id=uuid4())
    assert ChatHistory(path).usage("a") == (
        "input 0 (1/2 reported) · output 1 (1/2 reported) · 1/2 requests unreported"
    )


def test_initial_question_survives_background_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace
    from threading import Event

    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.runnables import RunnableLambda
    from textual.widgets import Static

    from thesis_system.agents.thesis_parser import ThesisParse

    first, release = Event(), Event()
    settings = Settings(tmp_path, REPO_ROOT / "config/risk.toml", REPO_ROOT / "config/app.toml")
    replay = ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/thin_chain.json").read_bytes()
    )
    app = ThesisApp(settings, replay=replay)
    parsed = ThesisParse(
        direction="neutral",
        horizon="unknown",
        clarification_questions=["Which ticker?", "What horizon?"],
    )
    structured = FakeMessagesListChatModel(responses=[AIMessage(content=parsed.model_dump_json())])
    public = FakeMessagesListChatModel(
        responses=[
            AIMessage(
                content="recorded",
                usage_metadata={
                    "input_tokens": 6,
                    "output_tokens": 4,
                    "total_tokens": 10,
                },
            )
        ]
    )

    class Recorded:
        def with_structured_output(self, schema: object) -> object:
            return structured | RunnableLambda(
                lambda message: ThesisParse.model_validate_json(message.text)
            )

        def stream(self, messages: object) -> Iterator[AIMessageChunk]:
            public.invoke("fixture")
            yield AIMessageChunk(
                content=[
                    {"type": "reasoning", "text": "private"},
                    {"type": "text", "text": "Which ticker"},
                ]
            )
            first.set()
            assert release.wait(6)
            yield AIMessageChunk(content=" should we assess?")

    monkeypatch.setattr("thesis_system.agents.thesis_parser.chat_model", lambda *_: Recorded())
    parser = LangChainThesisParser(load_app_config(settings.app_config_path).models, app._on_delta)
    app.context = replace(app.context, thesis_parser=parser)

    async def scenario() -> None:
        async with app.run_test() as pilot:
            composer = app.query_one(Input)
            composer.value = "Original thesis"
            await pilot.press("enter")
            assert await asyncio.to_thread(first.wait, 4)
            assert "Which ticker" in str(app.query_one("#active", Static).render())
            session_a = app.history.sessions()[0][0]
            composer.value = "unfinished A"
            await pilot.press("ctrl+n")
            session_b = app._session
            assert session_b and session_a != session_b
            composer.value = "unfinished B"
            release.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert composer.value == "unfinished B"
            assert not app.query_one(RichLog).lines
            assert "ticker" not in str(app.query_one("#active", Static).render())
            assert app.history.usage(session_b) == "Usage unreported"
            await pilot.press("ctrl+r", "enter")
            await pilot.pause()
            assert composer.value == "unfinished A"
            question = "Which ticker should we assess?"
            assert app.history.transcript(session_a).count("QUESTION 1\n" + question) == 1
            assert "private" not in "\n".join(app.history.transcript(session_a))
            snapshot = app.graph.get_state({"configurable": {"thread_id": session_a}})
            assert snapshot.interrupts[0].value["clarifications"] == [question]
            assert "1/2 requests unreported" in app.history.usage(session_a)
            await pilot.press("ctrl+r", "down", "enter")
            await pilot.pause()
            assert composer.value == "unfinished B"

    asyncio.run(scenario())


def test_usage_callback_reaches_synthesis_and_quant_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.runnables import RunnableLambda

    from thesis_system.quant.authoring import AuthoredArtifacts
    from thesis_system.quant.construction import ConstructionRequest, prepare_construction
    from thesis_system.quant.workflow import model_author

    models = load_app_config(REPO_ROOT / "config/app.toml").models
    history = ChatHistory(tmp_path / "records.db")
    artifacts = AuthoredArtifacts(
        candidate_source="fixture", gate_suite_source="fixture", reference_cases_json="{}"
    )
    model = FakeMessagesListChatModel(
        responses=[
            AIMessage(
                content="Completed draft",
                usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5},
            ),
            AIMessage(content=artifacts.model_dump_json()),
        ]
    )

    class AuthorModel:
        def with_structured_output(self, schema: object) -> object:
            return model | RunnableLambda(
                lambda msg: AuthoredArtifacts.model_validate_json(msg.text)
            )

    monkeypatch.setattr("thesis_system.agents.thesis_parser.chat_model", lambda *_: model)
    monkeypatch.setattr("thesis_system.quant.workflow.chat_model", lambda *_: AuthorModel())
    context = prepare_construction(
        ConstructionRequest(query="fixture", tool_id="test", tier="general")
    )

    def run(_: str) -> str:
        draft = LangChainThesisParser(models).assemble("recorded dialogue")
        assert model_author(models)(context, "{}") == artifacts
        return draft

    assert (
        RunnableLambda(run).invoke("", {"callbacks": [RequestUsage(history, "origin")]})
        == "Completed draft"
    )
    assert history.usage("origin") == (
        "input 2 (1/2 reported) · output 3 (1/2 reported) · 1/2 requests unreported"
    )
