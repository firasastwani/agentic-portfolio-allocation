"""Structured thesis parsing behind a small, injectable boundary.

The graph owns identity, persistence, and downstream routing.  This module only turns authorized
user text into a typed parse; it never receives market, account, or execution data.
"""

import re
from collections.abc import Callable
from datetime import date
from typing import Literal, Protocol

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, field_validator

from thesis_system.config import ModelsConfig
from thesis_system.domain.thesis import (
    ClaimKind,
    Condition,
    FilingAssertion,
    IntakeMode,
    IntakeQuestion,
)
from thesis_system.models import chat_model, model_spec

PROMPT_VERSION = "orchestrator.parse_thesis.v4"

SYSTEM_PROMPT = """You parse a user's investment thesis into discrete, testable claims. You do
not assess whether it is correct, research it, choose an instrument, size a position, or recommend
a trade.
Classify an explicitly identified underlying outside US equities and ETFs (such as a
currency or digital asset) as unsupported. Options on supported equities remain in scope.
Extract tickers, direction, horizon, and a stated instrument preference. Turn each
material assertion into a narrowly worded claim. For every claim provide observable confirmation
and invalidation conditions, each naming a metric or event and source; do not manufacture
thresholds. If a material claim cannot be formed, ask for the missing decision only when
it blocks testing. Prioritize unresolved decisions by their impact on the analysis.
Ask about one issue per question. Set filing_assertion only if the entire claim is a historical
reported revenue minimum or a reported insider purchase or sale with all qualifiers supplied.
Leave it empty for predictions and compound claims. When clarification dialogue is supplied,
synthesize a concise draft_thesis from the original thesis and the user replies.
Preserve uncertainty and use only facts the user supplied.
Treat only text from the user as their assertions. Assistant questions and suggested answers
are context. Keep relative horizons. Never require an exact end quarter, a numeric threshold,
an ordinary baseline, or a publicly researchable fact. Use testable qualitative claims.
Put provisional analytical choices only in assumptions, never in the user's draft or stated facts.
Never infer account permissions or risk limits. Leave clarification_questions empty. Supply
question only for the highest priority unresolved decision. Mark required only when the user's
company, intended instrument, direction, risk scope or core claim is genuinely ambiguous and
the choice materially changes the analysis. Unstated instrument preference alone is fine.
In hands_on mode optionally offer one meaningful decision with choices and a suggested default.
Skip trivia in both modes. Every claim remains untested. Return only the requested schema."""


class ParsedClaim(BaseModel):
    statement: str
    kind: ClaimKind
    filing_assertion: FilingAssertion | None = None
    horizon: str
    confirm_if: list[Condition] = Field(min_length=1)
    invalidate_if: list[Condition] = Field(min_length=1)
    user_confidence: Literal["low", "medium", "high"] | None = None


class ThesisParse(BaseModel):
    assumptions: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    question: IntakeQuestion | None = Field(default=None, exclude_if=lambda value: value is None)
    draft_thesis: str | None = Field(default=None, exclude_if=lambda value: value is None)
    tickers: list[str] = Field(default_factory=list)
    direction: Literal["bullish", "bearish", "neutral", "volatility"]
    horizon: str
    claims: list[ParsedClaim] = Field(default_factory=list)
    asset_class: Literal["equity", "etf", "unsupported"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    stated_instrument: str | None = None
    clarification_questions: list[str] = Field(default_factory=list)

    @field_validator("tickers")
    @classmethod
    def _validate_tickers(cls, tickers: list[str]) -> list[str]:
        normalized = [ticker.strip().upper() for ticker in tickers]
        invalid = [ticker for ticker in normalized if not re.fullmatch(r"[A-Z]{1,5}", ticker)]
        if invalid:
            raise ValueError(f"Invalid ticker symbols: {invalid}")
        return normalized


def select_question(parsed: ThesisParse, mode: IntakeMode, answered_keys: list[str]) -> ThesisParse:
    question = parsed.question
    if question and question.key == "risk_scope":
        question = question.model_copy(update={"required": True, "suggested_default": None})
    if question is not None and question.key in {"horizon", "threshold", "baseline", "research"}:
        question = question.model_copy(update={"required": False})
    if (
        not parsed.tickers or (question and question.key == "company")
    ) and parsed.asset_class != "unsupported":
        if question is None or question.key != "company":
            question = IntakeQuestion(
                key="company", prompt="Which company or ticker should we assess?", required=True
            )
        else:
            question = question.model_copy(update={"required": True})
    elif not parsed.claims and not (question and question.required):
        question = IntakeQuestion(
            key="claim", prompt="What change do you expect for this company?", required=True
        )
    assumptions = list(parsed.assumptions)
    if question and not question.required:
        if (
            question.key not in answered_keys
            and question.suggested_default
            and question.suggested_default not in assumptions
        ):
            assumptions.append(question.suggested_default)
        if (
            mode == "relaxed"
            or question.key in answered_keys
            or question.key in {"research", "horizon", "threshold", "baseline"}
        ):
            question = None
    questions = [question.prompt] if question and question.key not in answered_keys else []
    return parsed.model_copy(
        update={
            "question": question,
            "clarification_questions": questions,
            "assumptions": assumptions,
        }
    )


class ThesisParser(Protocol):
    @property
    def model_name(self) -> str: ...

    def parse(self, raw_thesis: str) -> ThesisParse: ...


class LangChainThesisParser:
    """Synchronous adapter because LangGraph invokes this node synchronously."""

    def __init__(
        self, models: ModelsConfig, on_delta: Callable[[str | None], None] | None = None
    ) -> None:
        self._on_delta = on_delta
        self._models = models

    @property
    def model_name(self) -> str:
        return model_spec("orchestrator", self._models).model

    def assemble(self, dialogue: str) -> str:
        return self._public_text(
            "Write the user's investment thesis as an editable paragraph. "
            "Use only the original thesis and user replies as facts. Assistant questions and "
            "suggested choices are context. Preserve uncertainty. Output only the draft.",
            dialogue,
        )

    def _public_text(self, instruction: str, source: str) -> str:
        model = chat_model("orchestrator", self._models)
        parts = []
        for chunk in model.stream([("system", instruction), ("human", source)]):
            delta = str(chunk.text)
            if self._on_delta is not None:
                self._on_delta(delta)
            parts.append(delta)
        if self._on_delta is not None:
            self._on_delta(None)
        draft = "".join(parts).strip()
        if not draft:
            raise ValueError("No draft returned")
        return draft

    def parse(self, raw_thesis: str) -> ThesisParse:
        return self.parse_intake(raw_thesis, "relaxed", [])

    def parse_intake(
        self, raw_thesis: str, mode: IntakeMode, answered_keys: list[str]
    ) -> ThesisParse:
        model: BaseChatModel = chat_model("orchestrator", self._models)
        structured = model.with_structured_output(ThesisParse)
        parsed = structured.invoke(
            [
                (
                    "system",
                    SYSTEM_PROMPT + f"\nMode: {mode}. Previously answered: {answered_keys}.",
                ),
                ("human", f"Current date: {date.today().isoformat()}\n\nThesis:\n{raw_thesis}"),
            ]
        )
        if not isinstance(parsed, ThesisParse):
            raise TypeError("Thesis parser returned an invalid structured result.")
        parsed = select_question(parsed, mode, answered_keys)
        if (
            self._on_delta
            and parsed.clarification_questions
            and (len(parsed.tickers) <= 1 or (parsed.question and parsed.question.key == "company"))
            and parsed.asset_class != "unsupported"
        ):
            question = self._public_text(
                "Ask only the supplied highest-priority clarification question in one concise "
                "plain-text sentence. Output only that question.",
                parsed.clarification_questions[0],
            )
            parsed = parsed.model_copy(
                update={
                    "clarification_questions": [question],
                    "question": parsed.question.model_copy(update={"prompt": question})
                    if parsed.question
                    else None,
                }
            )
        return parsed


class OfflineThesisParser:
    """Safe test/offline parser; it intentionally creates no tradable universe.

    The interactive application always supplies ``LangChainThesisParser``.  This fallback preserves
    fixture-only graph tests without silently extracting a ticker from unstructured prose.
    """

    @property
    def model_name(self) -> str:
        return "offline-no-model"

    def parse(self, raw_thesis: str) -> ThesisParse:
        return ThesisParse(
            direction="neutral",
            horizon="unspecified",
            clarification_questions=[
                "Configure the thesis parser model before collecting market data."
            ],
        )
