from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

ClaimKind = Literal["valuation", "fundamental", "flow", "macro", "event", "instrument"]
ClaimStatus = Literal["untested", "supported", "contradicted", "mixed", "insufficient_evidence"]


class Condition(BaseModel):
    description: str
    metric: str | None = None
    operator: Literal["<", "<=", ">", ">=", "crosses", "event"] | None = None
    threshold: float | str | None = None
    source: str
    observe_by: date | None = None


class Claim(BaseModel):
    id: str
    statement: str
    kind: ClaimKind
    horizon: str
    confirm_if: list[Condition] = Field(default_factory=list)
    invalidate_if: list[Condition] = Field(min_length=1)
    user_confidence: Literal["low", "medium", "high"] | None = None
    # Set by the decision agent from cited evidence, never by the parser.
    status: ClaimStatus = "untested"
    evidence_ids: list[str] = Field(default_factory=list)


class Thesis(BaseModel):
    id: str
    raw_text: str
    tickers: list[str]
    direction: Literal["bullish", "bearish", "neutral", "volatility"]
    horizon: str
    claims: list[Claim]
    # Tested against alternatives as an `instrument` claim, not obeyed.
    stated_instrument: str | None = None
    parser_model: str
    parser_prompt_version: str
