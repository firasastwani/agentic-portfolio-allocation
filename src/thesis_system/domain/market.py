"""Validated market-data records shared between agents.

These models represent usable data only. The market-data adapter is responsible for retaining
raw provider payloads and turning rejected data into validation failures rather than snapshots.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Freshness = Literal["live", "cached_historical"]
OptionRight = Literal["call", "put"]


def _require_aware(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return value


class DataProvenance(BaseModel):
    """Origin and time labels required on every usable market-data record."""

    source: str = Field(min_length=1)
    retrieved_at: datetime
    as_of: datetime
    freshness: Freshness

    @model_validator(mode="after")
    def _timestamps_are_aware_and_ordered(self) -> "DataProvenance":
        _require_aware(self.retrieved_at, "retrieved_at")
        _require_aware(self.as_of, "as_of")
        if self.as_of > self.retrieved_at:
            raise ValueError("as_of cannot be later than retrieved_at")
        return self


class UnderlyingQuote(BaseModel):
    """A provider-normalized underlying quote; freshness is carried in provenance."""

    symbol: str = Field(min_length=1)
    bid: float = Field(ge=0)
    ask: float = Field(ge=0)
    last: float | None = Field(default=None, ge=0)
    provenance: DataProvenance

    @model_validator(mode="after")
    def _bid_does_not_exceed_ask(self) -> "UnderlyingQuote":
        if self.bid > self.ask:
            raise ValueError("quote bid cannot exceed ask")
        return self


class OptionQuote(BaseModel):
    """One normalized contract quote from an option chain."""

    contract_symbol: str = Field(min_length=1)
    underlying_symbol: str = Field(min_length=1)
    expiry: date
    strike: float = Field(gt=0)
    right: OptionRight
    bid: float = Field(ge=0)
    ask: float = Field(ge=0)
    last: float | None = Field(default=None, ge=0)
    volume: int | None = Field(default=None, ge=0)
    open_interest: int | None = Field(default=None, ge=0)
    implied_volatility: float | None = Field(default=None, ge=0)
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    provenance: DataProvenance

    @model_validator(mode="after")
    def _bid_does_not_exceed_ask(self) -> "OptionQuote":
        if self.bid > self.ask:
            raise ValueError("option bid cannot exceed ask")
        return self


class MarketSnapshot(BaseModel):
    """The validated, immutable-in-practice input to a single analytical run."""

    id: str = Field(min_length=1)
    ticker: str = Field(min_length=1)
    underlying: UnderlyingQuote
    option_chain: list[OptionQuote] = Field(default_factory=list)

    @model_validator(mode="after")
    def _records_belong_to_the_snapshot_ticker(self) -> "MarketSnapshot":
        if self.underlying.symbol != self.ticker:
            raise ValueError("underlying quote symbol must match snapshot ticker")
        if any(option.underlying_symbol != self.ticker for option in self.option_chain):
            raise ValueError("every option quote must match snapshot ticker")
        return self


class HistoricalBar(BaseModel):
    """One normalized OHLCV bar used only as cached historical data."""

    ticker: str = Field(min_length=1)
    interval: str = Field(min_length=1)
    as_of: datetime
    open: float = Field(ge=0)
    high: float = Field(ge=0)
    low: float = Field(ge=0)
    close: float = Field(ge=0)
    volume: float = Field(ge=0)
    provenance: DataProvenance

    @model_validator(mode="after")
    def _bar_is_well_formed(self) -> "HistoricalBar":
        _require_aware(self.as_of, "as_of")
        if self.low > self.high:
            raise ValueError("bar low cannot exceed high")
        if not self.low <= self.open <= self.high:
            raise ValueError("bar open must fall within low and high")
        if not self.low <= self.close <= self.high:
            raise ValueError("bar close must fall within low and high")
        if self.provenance.freshness != "cached_historical":
            raise ValueError("historical bars must be labeled cached_historical")
        return self
