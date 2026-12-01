import pytest
from pydantic import ValidationError

from thesis_system.agents.market_data import MarketDataValidationFailed, _ticker_from_thesis
from thesis_system.agents.thesis_parser import ThesisParse
from thesis_system.domain.thesis import Thesis


def _thesis(tickers: list[str]) -> Thesis:
    return Thesis(
        id="thesis_test",
        raw_text="test",
        tickers=tickers,
        direction="neutral",
        horizon="test",
        claims=[],
        parser_model="test",
        parser_prompt_version="test",
    )


def test_parsed_thesis_accepts_one_ticker() -> None:
    assert _ticker_from_thesis(_thesis(["SNEX"])) == "SNEX"


def test_parser_normalizes_and_rejects_invalid_tickers() -> None:
    assert ThesisParse(tickers=[" snex "], direction="bullish", horizon="one month").tickers == [
        "SNEX"
    ]
    with pytest.raises(ValidationError, match="Invalid ticker"):
        ThesisParse(tickers=["BRK.B"], direction="bullish", horizon="one month")


@pytest.mark.parametrize("tickers", [[], ["AAPL", "MSFT"]])
def test_parsed_thesis_fails_closed_without_exactly_one_ticker(tickers: list[str]) -> None:
    with pytest.raises(MarketDataValidationFailed, match="exactly one ticker"):
        _ticker_from_thesis(_thesis(tickers))
