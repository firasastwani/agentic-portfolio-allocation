from datetime import UTC, datetime, timedelta
from typing import Any

from thesis_system.domain import DataProvenance, HistoricalBar
from thesis_system.market_data import (
    HistoricalCache,
    HistoryRequest,
    SnapshotArchive,
    WebullMarketData,
)
from thesis_system.market_data.webull import _history_records


def _bar(at: datetime) -> HistoricalBar:
    return HistoricalBar(
        ticker="SNEX",
        interval="D",
        as_of=at,
        open=90,
        high=95,
        low=89,
        close=92,
        volume=10_000,
        provenance=DataProvenance(
            source="webull", retrieved_at=at, as_of=at, freshness="cached_historical"
        ),
    )


def test_historical_cache_checks_coverage_before_fetching(tmp_path: Any) -> None:
    at = datetime(2026, 11, 28, tzinfo=UTC)
    request = HistoryRequest(ticker="SNEX", interval="D", start=at, end=at)
    cache = HistoricalCache(tmp_path)
    calls = 0

    def fetch(_: HistoryRequest) -> list[HistoricalBar]:
        nonlocal calls
        calls += 1
        return [_bar(at)]

    first, first_from_cache = cache.get_or_fetch(request, fetch)
    second, second_from_cache = cache.get_or_fetch(request, fetch)

    assert calls == 1
    assert first_from_cache is False
    assert second_from_cache is True
    assert second == first
    assert (
        tmp_path / "market_data" / "history" / "ticker=SNEX" / "interval=D" / "bars.parquet"
    ).exists()


def test_historical_cache_fetches_only_the_uncovered_portion(tmp_path: Any) -> None:
    cache = HistoricalCache(tmp_path)
    year_2025 = HistoryRequest(
        ticker="SNEX",
        interval="D",
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, 23, 59, tzinfo=UTC),
    )
    requested = HistoryRequest(
        ticker="SNEX",
        interval="D",
        start=datetime(2024, 1, 1, tzinfo=UTC),
        end=year_2025.end,
    )

    cache.get_or_fetch(year_2025, lambda range_: [_bar(range_.start)])
    provider_requests: list[HistoryRequest] = []

    def fetch(range_: HistoryRequest) -> list[HistoricalBar]:
        provider_requests.append(range_)
        return [_bar(range_.start)]

    _, from_cache = cache.get_or_fetch(requested, fetch)

    assert from_cache is False
    assert provider_requests == [
        HistoryRequest(
            ticker="SNEX",
            interval="D",
            start=requested.start,
            end=year_2025.start - timedelta(microseconds=1),
        )
    ]


def test_webull_history_normalizer_flattens_batch_envelope() -> None:
    records = _history_records(
        {
            "result": [
                {
                    "symbol": "SNEX",
                    "result": [
                        {
                            "time": "2026-11-30T05:00:00.000+0000",
                            "open": "90",
                            "high": "95",
                            "low": "89",
                            "close": "92",
                            "volume": "10000",
                        }
                    ],
                }
            ]
        }
    )

    assert records == [
        {
            "time": "2026-11-30T05:00:00.000+0000",
            "open": "90",
            "high": "95",
            "low": "89",
            "close": "92",
            "volume": "10000",
        }
    ]


class _Response:
    status_code = 200

    def __init__(self, body: Any) -> None:
        self._body = body

    def json(self) -> Any:
        return self._body


class _MarketData:
    def get_snapshot(self, *_: Any, **__: Any) -> _Response:
        return _Response(
            [
                {
                    "symbol": "SNEX",
                    "bid": "90.00",
                    "ask": "90.20",
                    "price": "90.10",
                    "last_trade_time": 1760000000000,
                }
            ]
        )


class _OptionMarketData:
    def get_option_snapshot(self, *_: Any, **__: Any) -> _Response:
        return _Response(
            [
                {
                    "symbol": "SNEX271217C00100000",
                    "bid": "4.00",
                    "ask": "4.20",
                    "price": "4.10",
                    "volume": "10",
                    "open_interest": "100",
                    "imp_vol": "0.42",
                    "delta": "0.45",
                    "last_trade_time": 1760000000000,
                }
            ]
        )


class _Instrument:
    def __init__(self) -> None:
        self.pagination_keys: list[str | None] = []

    def list_option_contracts(
        self, *_: Any, pagination_key: str | None = None, **__: Any
    ) -> _Response:
        self.pagination_keys.append(pagination_key)
        if pagination_key is None:
            return _Response(
                {
                    "data": [
                        {"symbol": "SNEX271217C00100000"},
                        {"symbol": "OTHER271217C00100000"},
                    ],
                    "pagination_key": "page-2",
                }
            )
        return _Response(
            {
                "data": [
                    {"option_symbol": "SNEX271217P00090000"},
                    {"symbol": "SNEX271217C00100000"},
                ]
            }
        )


class _Client:
    market_data = _MarketData()
    option_market_data = _OptionMarketData()
    instrument = _Instrument()


def test_webull_snapshot_is_normalized_and_archived(tmp_path: Any) -> None:
    client = WebullMarketData(_Client(), HistoricalCache(tmp_path), SnapshotArchive(tmp_path))

    snapshot = client.fetch_snapshot("SNEX", ["SNEX271217C00100000"])

    assert snapshot.underlying.bid == 90
    assert snapshot.option_chain[0].strike == 100
    assert snapshot.option_chain[0].implied_volatility == 0.42
    assert (tmp_path / "snapshots" / "market" / f"{snapshot.id}.json").exists()


def test_option_contract_discovery_pages_and_excludes_other_underlyings(tmp_path: Any) -> None:
    client = _Client()
    market_data = WebullMarketData(client, HistoricalCache(tmp_path), SnapshotArchive(tmp_path))

    symbols = market_data.discover_option_symbols("SNEX")

    assert symbols == ["SNEX271217C00100000", "SNEX271217P00090000"]
    assert client.instrument.pagination_keys == [None, "page-2"]
