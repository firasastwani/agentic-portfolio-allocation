from datetime import UTC, datetime, timedelta

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain import (
    DataProvenance,
    MarketSnapshot,
    OptionQuote,
    UnderlyingQuote,
)
from thesis_system.market_data.validation import MarketDataValidator

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _quote(*, as_of: datetime = NOW, bid: float = 100, ask: float = 101) -> UnderlyingQuote:
    return UnderlyingQuote(
        symbol="SNEX",
        bid=bid,
        ask=ask,
        provenance=DataProvenance(source="webull", retrieved_at=NOW, as_of=as_of, freshness="live"),
    )


def _snapshot(
    *, quote: UnderlyingQuote | None = None, option: OptionQuote | None = None
) -> MarketSnapshot:
    return MarketSnapshot(
        id="snapshot_1",
        ticker="SNEX",
        underlying=quote or _quote(),
        option_chain=[option] if option else [],
    )


def _option(
    *,
    bid: float = 5,
    ask: float = 5.2,
    open_interest: int | None = 100,
    underlying_price: float | None = None,
) -> OptionQuote:
    return OptionQuote(
        contract_symbol="SNEX271217C00100000",
        underlying_symbol="SNEX",
        expiry="2027-12-17",
        strike=100,
        right="call",
        underlying_price=underlying_price,
        bid=bid,
        ask=ask,
        open_interest=open_interest,
        provenance=DataProvenance(source="webull", retrieved_at=NOW, as_of=NOW, freshness="live"),
    )


def test_stale_underlying_blocks_pricing_during_market_hours() -> None:
    validator = MarketDataValidator(MarketDataValidationConfig(live_max_age_seconds=60))
    snapshot = _snapshot(quote=_quote(as_of=NOW - timedelta(seconds=61)))

    report = validator.validate(
        snapshot,
        now=NOW,
        market_is_open=True,
        purpose="pricing",
    )

    assert report.usable_for_pricing is False
    assert {issue.code for issue in report.snapshot_issues} == {"stale_live_quote"}


def test_thin_option_is_excluded_without_blocking_the_valid_underlying() -> None:
    validator = MarketDataValidator(
        MarketDataValidationConfig(max_option_spread_pct=0.20, min_option_open_interest=10)
    )
    snapshot = _snapshot(option=_option(bid=1, ask=2, open_interest=0))

    report = validator.validate(
        snapshot,
        now=NOW,
        market_is_open=True,
        purpose="pricing",
    )

    assert report.usable_for_pricing is True
    assert report.usable_contract_symbols == []
    assert {issue.code for issue in report.contracts[0].issues} == {
        "option_open_interest_too_low",
        "option_spread_too_wide",
    }


def test_market_closed_data_cannot_be_used_for_current_pricing() -> None:
    validator = MarketDataValidator(MarketDataValidationConfig())

    report = validator.validate(
        _snapshot(),
        now=NOW,
        market_is_open=False,
        purpose="pricing",
    )

    assert report.usable_for_pricing is False
    assert {issue.code for issue in report.snapshot_issues} == {"market_closed_for_pricing"}


def test_contract_with_stale_underlying_reference_is_excluded() -> None:
    validator = MarketDataValidator(
        MarketDataValidationConfig(max_chain_underlying_deviation_pct=0.01)
    )

    report = validator.validate(
        _snapshot(option=_option(underlying_price=110)),
        now=NOW,
        market_is_open=True,
        purpose="pricing",
    )

    assert report.usable_for_pricing is True
    assert report.usable_contract_symbols == []
    assert {issue.code for issue in report.contracts[0].issues} == {"option_underlying_mismatch"}


def test_crossed_contract_is_preserved_then_rejected_by_validation() -> None:
    validator = MarketDataValidator(MarketDataValidationConfig())

    report = validator.validate(
        _snapshot(option=_option(bid=5.2, ask=5)),
        now=NOW,
        market_is_open=True,
        purpose="pricing",
    )

    assert report.usable_contract_symbols == []
    assert {issue.code for issue in report.contracts[0].issues} == {"option_locked_or_crossed"}
