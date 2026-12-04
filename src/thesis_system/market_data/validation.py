"""Deterministic market-data quality gate; no LLM sees an unvalidated snapshot."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain.market import MarketSnapshot, OptionQuote, UnderlyingQuote

IssueLevel = Literal["error", "warning"]
ValidationPurpose = Literal["analysis", "pricing"]


class ValidationIssue(BaseModel):
    code: str
    level: IssueLevel
    message: str


class ContractValidation(BaseModel):
    contract_symbol: str
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def usable(self) -> bool:
        return not any(issue.level == "error" for issue in self.issues)


class SettledClose(BaseModel):
    ticker: str
    price: float = Field(gt=0, allow_inf_nan=False)
    source: str
    adjustment_basis: Literal["forward_adjusted"] = "forward_adjusted"
    bar_date_label: AwareDatetime
    session_close: AwareDatetime
    retrieved_at: AwareDatetime


class MarketDataValidationReport(BaseModel):
    snapshot_id: str
    settled_close: SettledClose | None = Field(default=None, exclude_if=lambda v: v is None)
    analysis_only: bool = Field(default=False, exclude_if=lambda v: not v)
    snapshot_issues: list[ValidationIssue] = Field(default_factory=list)
    contracts: list[ContractValidation] = Field(default_factory=list)

    @property
    def usable_for_pricing(self) -> bool:
        return not self.analysis_only and not any(
            issue.level == "error" for issue in self.snapshot_issues
        )

    @property
    def usable_contract_symbols(self) -> list[str]:
        if self.analysis_only:
            return []
        return [contract.contract_symbol for contract in self.contracts if contract.usable]


class MarketDataValidator:
    def __init__(self, cfg: MarketDataValidationConfig) -> None:
        self._cfg = cfg

    @property
    def policy(self) -> MarketDataValidationConfig:
        return self._cfg

    def quote_deadline(self, as_of: datetime) -> datetime:
        return as_of + timedelta(seconds=self._cfg.live_max_age_seconds)

    def validate(
        self,
        snapshot: MarketSnapshot,
        *,
        now: datetime,
        market_is_open: bool,
        purpose: ValidationPurpose,
    ) -> MarketDataValidationReport:
        issues = self._validate_underlying(
            snapshot.underlying,
            now=now,
            market_is_open=market_is_open,
            purpose=purpose,
        )
        contracts = [
            self._validate_contract(
                option,
                underlying=snapshot.underlying,
                now=now,
                market_is_open=market_is_open,
                purpose=purpose,
            )
            for option in snapshot.option_chain
        ]
        return MarketDataValidationReport(
            snapshot_id=snapshot.id,
            analysis_only=purpose == "analysis" or not market_is_open,
            snapshot_issues=issues,
            contracts=contracts,
        )

    def _validate_underlying(
        self,
        quote: UnderlyingQuote,
        *,
        now: datetime,
        market_is_open: bool,
        purpose: ValidationPurpose,
    ) -> list[ValidationIssue]:
        issues = self._validate_live_age(
            label="underlying quote",
            as_of=quote.provenance.as_of,
            freshness=quote.provenance.freshness,
            now=now,
            market_is_open=market_is_open,
            purpose=purpose,
        )
        if quote.bid <= 0:
            issues.append(self._error("underlying_zero_bid", "Underlying quote has a zero bid."))
        if quote.bid >= quote.ask:
            issues.append(
                self._error(
                    "underlying_locked_or_crossed", "Underlying quote is locked or crossed."
                )
            )
        return issues

    def _validate_contract(
        self,
        option: OptionQuote,
        *,
        underlying: UnderlyingQuote,
        now: datetime,
        market_is_open: bool,
        purpose: ValidationPurpose,
    ) -> ContractValidation:
        issues = self._validate_live_age(
            label=f"option {option.contract_symbol}",
            as_of=option.provenance.as_of,
            freshness=option.provenance.freshness,
            now=now,
            market_is_open=market_is_open,
            purpose=purpose,
        )
        if option.bid <= 0:
            issues.append(self._error("option_zero_bid", "Option contract has a zero bid."))
        if option.bid >= option.ask:
            issues.append(
                self._error("option_locked_or_crossed", "Option contract is locked or crossed.")
            )
        if option.expiry < now.date():
            issues.append(self._error("option_expired", "Option contract has expired."))
        if option.underlying_price is not None and underlying.bid + underlying.ask > 0:
            underlying_mid = (underlying.bid + underlying.ask) / 2
            deviation = abs(option.underlying_price - underlying_mid) / underlying_mid
            if deviation > self._cfg.max_chain_underlying_deviation_pct:
                issues.append(
                    self._error(
                        "option_underlying_mismatch",
                        "Option contract's underlying price differs materially from the "
                        "snapshot's live underlying midpoint.",
                    )
                )
        if (
            option.open_interest is None
            or option.open_interest < self._cfg.min_option_open_interest
        ):
            issues.append(
                self._error(
                    "option_open_interest_too_low",
                    "Option open interest is missing or below the configured minimum.",
                )
            )
        mid = (option.bid + option.ask) / 2
        if mid == 0:
            issues.append(self._error("option_zero_mid", "Option contract has no usable midpoint."))
        elif (option.ask - option.bid) / mid > self._cfg.max_option_spread_pct:
            issues.append(
                self._error(
                    "option_spread_too_wide", "Option spread exceeds the configured maximum."
                )
            )
        return ContractValidation(contract_symbol=option.contract_symbol, issues=issues)

    def _validate_live_age(
        self,
        *,
        label: str,
        as_of: datetime,
        freshness: str,
        now: datetime,
        market_is_open: bool,
        purpose: ValidationPurpose,
    ) -> list[ValidationIssue]:
        if freshness != "live":
            return [self._error("not_live", f"{label.capitalize()} is not labeled live.")]
        age_seconds = (now - as_of).total_seconds()
        if age_seconds < 0:
            return [
                self._error("future_timestamp", f"{label.capitalize()} has a future timestamp.")
            ]
        if market_is_open and age_seconds > self._cfg.live_max_age_seconds:
            return [
                self._error(
                    "stale_live_quote", f"{label.capitalize()} is stale during market hours."
                )
            ]
        if not market_is_open and purpose == "pricing":
            return [
                self._error(
                    "market_closed_for_pricing",
                    "Market-closed quotes may be used for analysis, never for current pricing.",
                )
            ]
        if not market_is_open and age_seconds > self._cfg.closed_analysis_max_age_seconds:
            return [
                self._error("stale_closed_quote", f"{label.capitalize()} is too old for analysis.")
            ]
        if not market_is_open:
            return [
                ValidationIssue(
                    code="market_closed",
                    level="warning",
                    message="Using the last market quote for analysis only.",
                )
            ]
        return []

    @staticmethod
    def _error(code: str, message: str) -> ValidationIssue:
        return ValidationIssue(code=code, level="error", message=message)
