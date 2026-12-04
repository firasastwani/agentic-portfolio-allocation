from datetime import date
from decimal import Decimal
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


class RevenueAssertion(BaseModel):
    metric: Literal["reported_revenue"]
    duration: Literal["quarter", "year"]
    period_end: date
    segment: str | None = Field(default=None, min_length=1, max_length=100)
    minimum_usd_millions: Decimal = Field(ge=0, allow_inf_nan=False)


class InsiderAssertion(BaseModel):
    metric: Literal["reported_insider_trade"]
    transaction_date: date
    owner_cik: str = Field(pattern=r"^\d{10}$")
    transaction: Literal["purchase", "sale"]


class ReportedMetricAssertion(BaseModel):
    """Compare one identified financial-statement cell with an explicit minimum."""

    metric: Literal["disclosed_metric"]
    measure: Literal["segment income", "net income", "diluted EPS"]
    duration: Literal["quarter", "year"]
    period_end: date
    segment: str | None = None
    minimum: Decimal = Field(allow_inf_nan=False)


FilingAssertion = RevenueAssertion | InsiderAssertion | ReportedMetricAssertion


class Claim(BaseModel):
    id: str
    statement: str
    kind: ClaimKind
    filing_assertion: FilingAssertion | None = None
    horizon: str
    confirm_if: list[Condition] = Field(default_factory=list)
    invalidate_if: list[Condition] = Field(min_length=1)
    user_confidence: Literal["low", "medium", "high"] | None = None
    # Set by the decision agent from cited evidence, never by the parser.
    status: ClaimStatus = "untested"
    evidence_ids: list[str] = Field(default_factory=list)


IntakeMode = Literal["relaxed", "hands_on"]
QuestionKey = Literal[
    "company",
    "instrument",
    "direction",
    "risk_scope",
    "claim",
    "horizon",
    "baseline",
    "threshold",
    "research",
]


class IntakeQuestion(BaseModel):
    key: QuestionKey
    prompt: str = Field(min_length=1)
    required: bool
    choices: list[str] = Field(default_factory=list, max_length=3)
    suggested_default: str | None = None


class Thesis(BaseModel):
    id: str
    raw_text: str
    tickers: list[str]
    direction: Literal["bullish", "bearish", "neutral", "volatility"]
    horizon: str
    claims: list[Claim]
    # Tested against alternatives as an `instrument` claim, not obeyed.
    asset_class: Literal["equity", "etf", "unsupported"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    stated_instrument: str | None = None
    # A parser may deliberately leave an ambiguous assertion out of ``claims``.  Retaining its
    # question makes that omission visible and prevents downstream nodes from guessing.
    clarification_questions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    question: IntakeQuestion | None = Field(default=None, exclude_if=lambda value: value is None)
    parser_model: str
    parser_prompt_version: str
