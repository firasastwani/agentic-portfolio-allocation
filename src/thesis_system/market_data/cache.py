"""Cache-first historical OHLCV storage backed by DuckDB and Parquet exports."""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
from pydantic import BaseModel, Field, model_validator

from thesis_system.domain.market import HistoricalBar, _require_aware


class HistoryRequest(BaseModel):
    ticker: str = Field(pattern=r"^[A-Z][A-Z0-9.-]{0,15}$")
    interval: str = Field(pattern=r"^[A-Za-z0-9]+$")
    start: datetime
    end: datetime

    @model_validator(mode="after")
    def _valid_range(self) -> "HistoryRequest":
        _require_aware(self.start, "start")
        _require_aware(self.end, "end")
        if self.start > self.end:
            raise ValueError("history start cannot be after end")
        return self


class HistoricalCache:
    """Avoids repeat historical API pulls while never serving data as current market data."""

    def __init__(self, workspace: Path) -> None:
        self._root = workspace / "market_data"
        self._root.mkdir(parents=True, exist_ok=True)
        self._parquet_root = self._root / "history"
        self._parquet_root.mkdir(exist_ok=True)
        self._db_path = self._root / "history.duckdb"
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS historical_bar (
                    ticker VARCHAR NOT NULL,
                    interval VARCHAR NOT NULL,
                    as_of TIMESTAMPTZ NOT NULL,
                    open DOUBLE NOT NULL,
                    high DOUBLE NOT NULL,
                    low DOUBLE NOT NULL,
                    close DOUBLE NOT NULL,
                    volume DOUBLE NOT NULL,
                    source VARCHAR NOT NULL,
                    retrieved_at TIMESTAMPTZ NOT NULL,
                    PRIMARY KEY (ticker, interval, as_of)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history_coverage (
                    ticker VARCHAR NOT NULL,
                    interval VARCHAR NOT NULL,
                    start_at TIMESTAMPTZ NOT NULL,
                    end_at TIMESTAMPTZ NOT NULL,
                    retrieved_at TIMESTAMPTZ NOT NULL,
                    PRIMARY KEY (ticker, interval, start_at, end_at)
                )
                """
            )

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self._db_path))

    def has_coverage(self, request: HistoryRequest) -> bool:
        return not self.missing_ranges(request)

    def missing_ranges(self, request: HistoryRequest) -> list[HistoryRequest]:
        """Return the exact portions of a request not already covered by cached pulls."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT start_at, end_at FROM history_coverage
                WHERE ticker = ? AND interval = ? AND end_at >= ? AND start_at <= ?
                ORDER BY start_at, end_at
                """,
                [request.ticker, request.interval, request.start, request.end],
            ).fetchall()

        missing: list[HistoryRequest] = []
        cursor = request.start
        step = timedelta(microseconds=1)
        for covered_start, covered_end in rows:
            if covered_end < cursor:
                continue
            if covered_start > cursor:
                missing.append(
                    HistoryRequest(
                        ticker=request.ticker,
                        interval=request.interval,
                        start=cursor,
                        end=min(covered_start - step, request.end),
                    )
                )
            if covered_end >= request.end:
                return missing
            cursor = max(cursor, covered_end + step)
        if cursor <= request.end:
            missing.append(
                HistoryRequest(
                    ticker=request.ticker,
                    interval=request.interval,
                    start=cursor,
                    end=request.end,
                )
            )
        return missing

    def read(self, request: HistoryRequest) -> list[HistoricalBar]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ticker, interval, as_of, open, high, low, close, volume, source, retrieved_at
                FROM historical_bar
                WHERE ticker = ? AND interval = ? AND as_of >= ? AND as_of <= ?
                ORDER BY as_of
                """,
                [request.ticker, request.interval, request.start, request.end],
            ).fetchall()
        return [
            HistoricalBar.model_validate(
                {
                    "ticker": row[0],
                    "interval": row[1],
                    "as_of": row[2],
                    "open": row[3],
                    "high": row[4],
                    "low": row[5],
                    "close": row[6],
                    "volume": row[7],
                    "provenance": {
                        "source": row[8],
                        "retrieved_at": row[9],
                        "as_of": row[2],
                        "freshness": "cached_historical",
                    },
                }
            )
            for row in rows
        ]

    def get_or_fetch(
        self,
        request: HistoryRequest,
        fetcher: Callable[[HistoryRequest], Sequence[HistoricalBar]],
    ) -> tuple[list[HistoricalBar], bool]:
        """Return bars and whether they were served from cache before any provider call."""
        missing = self.missing_ranges(request)
        if not missing:
            return self.read(request), True
        for uncovered in missing:
            self.write(uncovered, list(fetcher(uncovered)))
        return self.read(request), False

    def write(self, request: HistoryRequest, bars: Sequence[HistoricalBar]) -> None:
        if any(bar.ticker != request.ticker or bar.interval != request.interval for bar in bars):
            raise ValueError("all cached bars must match the requested ticker and interval")
        if any(bar.as_of < request.start or bar.as_of > request.end for bar in bars):
            raise ValueError("cached bars must fall within the requested range")
        if not bars:
            raise ValueError("refusing to mark an empty historical response as cache coverage")

        retrieved_at = max(bar.provenance.retrieved_at for bar in bars)
        rows = [
            (
                bar.ticker,
                bar.interval,
                bar.as_of,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
                bar.provenance.source,
                bar.provenance.retrieved_at,
            )
            for bar in bars
        ]
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO historical_bar VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows
            )
            conn.execute(
                "INSERT OR REPLACE INTO history_coverage VALUES (?, ?, ?, ?, ?)",
                [request.ticker, request.interval, request.start, request.end, retrieved_at],
            )
            target = (
                self._parquet_root / f"ticker={request.ticker}" / f"interval={request.interval}"
            )
            target.mkdir(parents=True, exist_ok=True)
            parquet_path = target / "bars.parquet"
            escaped_path = str(parquet_path).replace("'", "''")
            copy_query = (
                "COPY (SELECT * FROM historical_bar "
                "WHERE ticker = ? AND interval = ? ORDER BY as_of) "
                f"TO '{escaped_path}' (FORMAT PARQUET)"
            )
            conn.execute(
                copy_query,
                [request.ticker, request.interval],
            )
