from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.conftest import REPO_ROOT
from thesis_system.agents.thesis_parser import ThesisParse, select_question
from thesis_system.config import RiskConfig
from thesis_system.domain.thesis import IntakeQuestion, Thesis
from thesis_system.graph.build import build_graph
from thesis_system.graph.state import RunContext
from thesis_system.replay import ReplayCase
from thesis_system.storage import Store


def snex() -> ThesisParse:
    return ReplayCase.model_validate_json(
        (REPO_ROOT / "tests/fixtures/replay/snex_2026_q4.json").read_bytes()
    ).parsed.model_copy(update={"horizon": "over the next few quarters"})


def horizon() -> IntakeQuestion:
    return IntakeQuestion(
        key="horizon",
        prompt="Which quarter marks the end of the thesis horizon?",
        required=True,
        choices=["Next few quarters", "A full year"],
        suggested_default="Use the next few quarters as the review window.",
    )


def test_relaxed_snex_omits_end_quarter_and_questionnaire() -> None:
    parsed = snex().model_copy(
        update={
            "question": horizon(),
            "clarification_questions": ["Which filing?", "What baseline?"] * 8,
        }
    )
    result = select_question(parsed, "relaxed", [])
    assert result.question is None and result.clarification_questions == []
    assert result.assumptions == [horizon().suggested_default]
    assert result.horizon == parsed.horizon and result.draft_thesis == parsed.draft_thesis


def test_hands_on_choice_is_optional() -> None:
    question = IntakeQuestion(
        key="instrument",
        required=False,
        prompt="Which exposure should receive the deeper comparison?",
        choices=["Existing shares", "July call"],
        suggested_default="Compare both equally.",
    )
    result = select_question(snex().model_copy(update={"question": question}), "hands_on", [])
    assert result.question and not result.question.required
    assert result.question.choices == question.choices
    assert not select_question(result, "hands_on", ["instrument"]).clarification_questions


def test_optional_skip_advances_claims_review(store: Store, risk: RiskConfig) -> None:
    class Recorded:
        model_name = "synthetic"

        def parse(self, text: str) -> ThesisParse:
            return snex().model_copy(
                update={
                    "question": IntakeQuestion(
                        key="claim",
                        required=False,
                        prompt="Which claim deserves more attention?",
                        choices=["Earnings", "Acquisition"],
                        suggested_default="Review both claims.",
                    )
                }
            )

    graph = build_graph(InMemorySaver(), review_claims=True)
    context = RunContext(store=store, risk=risk, thesis_parser=Recorded())
    config: RunnableConfig = {"configurable": {"thread_id": "skip"}}
    result = graph.invoke(
        {"raw_thesis": "Review SNEX.", "intake_mode": "hands_on"}, config, context=context
    )
    payload = result["__interrupt__"][0].value
    assert payload["ready"] and payload["reply_available"]
    assert payload["assumptions"] == ["Review both claims."]
    final = graph.invoke(Command(resume={"skip": True}), config, context=context)
    assert final["claims_confirmed"] and "approval" not in final


@pytest.mark.parametrize("resolved", [True, False])
def test_reassess_only_current_thesis(store: Store, risk: RiskConfig, resolved: bool) -> None:
    class Recorded:
        model_name = "synthetic"

        def parse(self, text: str) -> ThesisParse:
            if resolved and "User: shares" in text:
                return snex().model_copy(update={"draft_thesis": "Assess SNEX shares."})
            return snex().model_copy(
                update={
                    "question": IntakeQuestion(
                        key="instrument",
                        required=True,
                        prompt="Which exposure should drive the review?",
                    )
                }
            )

    graph = build_graph(InMemorySaver(), review_claims=True)
    context = RunContext(store=store, risk=risk, thesis_parser=Recorded())
    first: RunnableConfig = {"configurable": {"thread_id": "first"}}
    other: RunnableConfig = {"configurable": {"thread_id": "other"}}

    def start(config: RunnableConfig) -> Any:
        return graph.invoke({"raw_thesis": "Review SNEX exposure."}, config, context=context)

    initial = start(first)
    untouched = start(other)
    review = initial["__interrupt__"][0].value
    assert not review["ready"] and review["question"]["required"]
    updated = graph.invoke(Command(resume={"reply": "shares"}), first, context=context)
    payload = updated["__interrupt__"][0].value
    assert payload["ready"] is resolved
    assert not payload["clarifications"] and payload["question"] is None
    assert bool(payload["blocked_reason"]) is not resolved
    assert graph.get_state(other).values["thesis_id"] == untouched["thesis_id"]
    assert (
        store.get_record("thesis", initial["thesis_id"], Thesis).raw_text == "Review SNEX exposure."
    )
    if resolved:
        assert payload["draft"] == "Assess SNEX shares."


def test_missing_company_always_blocks() -> None:
    result = select_question(
        snex().model_copy(update={"tickers": [], "question": horizon()}), "relaxed", []
    )
    assert result.question and result.question.required and result.question.key == "company"
