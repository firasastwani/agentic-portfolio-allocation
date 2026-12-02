"""Typed, provenance-bearing output from the host-controlled quant coordinator."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator


class ExitRules(BaseModel):
    """Inclusive thresholds. IV is a decimal volatility, days are calendar days."""

    scale_out_bids: list[Annotated[float, Field(gt=0, allow_inf_nan=False)]] = Field(
        default_factory=list, max_length=16
    )
    earnings_days: int | None = Field(default=None, ge=0, strict=True)
    expiry_days: int | None = Field(default=None, ge=0, strict=True)
    premium_loss_fraction: float | None = Field(default=None, gt=0, le=1, allow_inf_nan=False)
    absolute_iv_change: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class InstrumentComparison(BaseModel):
    """Bounded comparison against shares, eligible options, and no trade."""

    ticker: str
    quantity: int = Field(gt=0, strict=True)
    limit_price: float = Field(gt=0, allow_inf_nan=False)
    fees: float = Field(ge=0, allow_inf_nan=False)
    shares: str = Field(min_length=1)
    no_trade: str = Field(min_length=1)
    options: str = Field(min_length=1)
    exit_plan: str = Field(min_length=1)
    change_mind: str = Field(min_length=1)
    exit_rules: ExitRules | None = Field(default=None, exclude_if=lambda value: value is None)
    target_bid: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, exclude_if=lambda v: v is None
    )
    invalidation_bid: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, exclude_if=lambda v: v is None
    )


class ShareComparison(InstrumentComparison):
    """Long shares at the observed ask."""

    @model_validator(mode="after")
    def _share_rules(self) -> "ShareComparison":
        rules = self.exit_rules
        if rules and any(
            value is not None
            for value in (rules.expiry_days, rules.premium_loss_fraction, rules.absolute_iv_change)
        ):
            raise ValueError("Expiry, premium loss and IV rules require an option")
        return self


class LongOptionComparison(InstrumentComparison):
    contract_symbol: str
    right: Literal["call", "put"]
    strike: float = Field(gt=0, allow_inf_nan=False)
    expiry: date
    multiplier: int = Field(gt=0, strict=True)
    break_even: float = Field(gt=0, allow_inf_nan=False)


class QuantResult(BaseModel):
    id: str
    thesis_id: str
    snapshot_id: str | None = None
    status: Literal["blocked", "complete"]
    blocking_reason: str | None = None
    searched_tool_ids: list[str] = Field(default_factory=list)
    tool_ids: list[str] = Field(default_factory=list)
    tool_hashes: dict[str, str] = Field(default_factory=dict)
    gate_evidence_hashes: dict[str, str] = Field(default_factory=dict)
    tool_versions: dict[str, int] = Field(default_factory=dict)
    outputs: dict[str, object] = Field(default_factory=dict)
    explanation: str = Field(max_length=2_000)
