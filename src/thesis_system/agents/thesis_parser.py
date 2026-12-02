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
from thesis_system.domain.thesis import ClaimKind, Condition, FilingAssertion
from thesis_system.models import chat_model, model_spec

PROMPT_VERSION = "orchestrator.parse_thesis.v3"

SYSTEM_PROMPT = """You parse a user's investment thesis into discrete, testable claims. You do
not assess whether it is correct, research it, choose an instrument, size a position, or recommend
a trade.
Classify an explicitly identified underlying outside US equities and ETFs (such as a
currency or digital asset) as unsupported. Options on supported equities remain in scope.
Extract tickers, direction, horizon, and a stated instrument preference. Turn each
material assertion into a narrowly worded claim. For every claim provide observable confirmation
and invalidation conditions, each naming a metric or event and source; do not manufacture
thresholds. If a falsifiable claim cannot be formed, omit it and add one concise clarification
question. Prioritize unresolved questions by their impact on testing the thesis.
Ask about one issue per question. Set filing_assertion only if the entire claim is a historical
reported revenue minimum or a reported insider purchase or sale with all qualifiers supplied.
Leave it empty for predictions and compound claims. When clarification dialogue is supplied,
synthesize a concise draft_thesis from the original thesis and the user replies.
Preserve uncertainty and use only facts the user supplied.
Every claim remains untested. Return only the requested schema."""


class ParsedClaim(BaseModel):
    statement: str
    kind: ClaimKind
    filing_assertion: FilingAssertion | None = None
    horizon: str
    confirm_if: list[Condition] = Field(min_length=1)
    invalidate_if: list[Condition] = Field(min_length=1)
    user_confidence: Literal["low", "medium", "high"] | None = None


class ThesisParse(BaseModel):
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
            "Preserve uncertainty. Use only supplied facts. Output only the draft.",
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
        model: BaseChatModel = chat_model("orchestrator", self._models)
        structured = model.with_structured_output(ThesisParse)
        parsed = structured.invoke(
            [
                ("system", SYSTEM_PROMPT),
                ("human", f"Current date: {date.today().isoformat()}\n\nThesis:\n{raw_thesis}"),
            ]
        )
        if not isinstance(parsed, ThesisParse):
            raise TypeError("Thesis parser returned an invalid structured result.")
        if (
            self._on_delta
            and parsed.clarification_questions
            and len(parsed.tickers) <= 1
            and parsed.asset_class != "unsupported"
        ):
            question = self._public_text(
                "Ask only the supplied highest-priority clarification question in one concise "
                "plain-text sentence. Output only that question.",
                parsed.clarification_questions[0],
            )
            parsed = parsed.model_copy(
                update={"clarification_questions": [question, *parsed.clarification_questions[1:]]}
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
