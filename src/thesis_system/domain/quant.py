"""Typed, provenance-bearing output from the host-controlled quant coordinator."""

from typing import Literal

from pydantic import BaseModel, Field


class ShareComparison(BaseModel):
    """Bounded result for a long-share proposal at the observed ask."""

    ticker: str
    quantity: int = Field(gt=0, strict=True)
    limit_price: float = Field(gt=0, allow_inf_nan=False)
    fees: float = Field(ge=0, allow_inf_nan=False)
    shares: str = Field(min_length=1)
    no_trade: str = Field(min_length=1)
    options: str = Field(min_length=1)
    exit_plan: str = Field(min_length=1)
    change_mind: str = Field(min_length=1)


class QuantResult(BaseModel):
    id: str
    thesis_id: str
    snapshot_id: str | None = None
    status: Literal["blocked", "complete"]
    blocking_reason: str | None = None
    searched_tool_ids: list[str] = Field(default_factory=list)
    tool_ids: list[str] = Field(default_factory=list)
    tool_hashes: dict[str, str] = Field(default_factory=dict)
    outputs: dict[str, object] = Field(default_factory=dict)
    explanation: str = Field(max_length=2_000)
