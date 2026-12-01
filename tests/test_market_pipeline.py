import json
from datetime import UTC, datetime
from pathlib import Path

from thesis_system.config import MarketDataValidationConfig
from thesis_system.domain import DataProvenance, MarketSnapshot, OptionQuote, UnderlyingQuote
from thesis_system.market_data.pipeline import MarketDataPipeline
from thesis_system.market_data.session import UsEquityMarketCalendar
from thesis_system.market_data.snapshots import SnapshotArchive
from thesis_system.market_data.validation import MarketDataValidator

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


class _Source:
    def fetch_full_option_chain(self, ticker: str) -> MarketSnapshot:
        provenance = DataProvenance(
            source="webull", retrieved_at=NOW, as_of=NOW, freshness="live"
        )
        return MarketSnapshot(
            id="snapshot_pipeline",
            ticker=ticker,
            underlying=UnderlyingQuote(symbol=ticker, bid=100, ask=101, provenance=provenance),
            option_chain=[
                OptionQuote(
                    contract_symbol="SNEX271217C00100000",
                    underlying_symbol=ticker,
                    expiry="2027-12-17",
                    strike=100,
                    right="call",
                    bid=1,
                    ask=2,
                    open_interest=0,
                    provenance=provenance,
                )
            ],
        )


def test_pipeline_persists_full_validation_report_with_rejected_contracts(tmp_path: Path) -> None:
    archive = SnapshotArchive(tmp_path)
    pipeline = MarketDataPipeline(
        _Source(),
        MarketDataValidator(MarketDataValidationConfig()),
        archive,
        UsEquityMarketCalendar(),
        clock=lambda: NOW,
    )

    collected = pipeline.collect("SNEX", purpose="pricing")

    assert collected.report.usable_for_pricing
    assert collected.report.usable_contract_symbols == []
    body = json.loads(
        (tmp_path / "snapshots" / "market" / "snapshot_pipeline.validation.json").read_text()
    )
    assert body["purpose"] == "pricing"
    assert body["market_is_open"] is True
    assert {issue["code"] for issue in body["report"]["contracts"][0]["issues"]} == {
        "option_open_interest_too_low",
        "option_spread_too_wide",
    }
