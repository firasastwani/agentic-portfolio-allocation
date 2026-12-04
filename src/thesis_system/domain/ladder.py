"""Persisted, informational buy-side limit ladder."""

from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt


class ReplayPriceReference(BaseModel):
    """An independent synthetic fair-price and tick capture, used only by offline replay."""

    snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    as_of: AwareDatetime
    symbols: list[str] = Field(min_length=1, max_length=2)
    fair_upper: Decimal = Field(gt=0, max_digits=15, decimal_places=8)
    tick: Decimal = Field(gt=0, max_digits=12, decimal_places=8)
    fees_per_unit: Decimal = Field(ge=0, max_digits=12, decimal_places=8)
    source: str = Field(pattern=r"^fixture:[A-Za-z0-9_./-]+$")


class WalkPolicy(BaseModel):
    model_config = ConfigDict(frozen=True)
    attempts: int = Field(default=5, ge=1, le=20)
    interval_seconds: PositiveInt = 15
    spread_fraction: Decimal = Field(default=Decimal("0.10"), gt=0, le=1)
    underlying_stop_fraction: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)


class ManualLadder(BaseModel):
    reason: str | None = None
    prices: list[Decimal] = Field(default_factory=list)
    bid: Decimal | None = None
    ask: Decimal | None = None
    ceiling: Decimal | None = None
    initial_spot: Decimal | None = None
    reference: ReplayPriceReference | None = None
    policy: WalkPolicy = Field(default_factory=WalkPolicy)
    used: int = 0
    as_of: AwareDatetime | None = None
    quote_as_of: AwareDatetime | None = None
    quantity: int | None = None
    total_fees: Decimal | None = None
    portfolio_deadline: AwareDatetime | None = None

    def display(self) -> str:
        if self.reason:
            return f"Manual limit ladder withheld: {self.reason}"
        assert self.reference and self.as_of and self.quote_as_of
        prices = " → ".join(format(value, "f") for value in self.prices)
        return (
            f"Offline manual DAY buy limits for {self.quantity} unit(s): {prices}. "
            f"Quote {self.bid}/{self.ask}, oldest input {self.quote_as_of.isoformat()}; "
            f"ceiling {self.ceiling}, "
            f"fair upper {self.reference.fair_upper}, tick {self.reference.tick}, "
            f"total fee provision USD {self.total_fees} ({self.reference.source}). "
            f"Wait {self.policy.interval_seconds}s between attempts. Recheck each quote; "
            f"re-anchor at the new midpoint under the same or lower cap. "
            f"Stop for revalidation if the underlying moves over "
            f"{100 * self.policy.underlying_stop_fraction}% from {self.initial_spot}. "
            "If exhausted without a fill, stop, cancel any outstanding manual limit and "
            "record no fill with the last quote. Review a liquid strike, single leg, or shares."
        )
