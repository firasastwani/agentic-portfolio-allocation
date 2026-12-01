"""The deterministic collection boundary used before any market data reaches reasoning."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from thesis_system.domain.market import MarketSnapshot
from thesis_system.market_data.session import UsEquityMarketCalendar, UsEquitySession
from thesis_system.market_data.snapshots import SnapshotArchive, ValidationArchiveRecord
from thesis_system.market_data.validation import (
    MarketDataValidationReport,
    MarketDataValidator,
    ValidationPurpose,
)


class FullChainSource(Protocol):
    def fetch_full_option_chain(self, ticker: str) -> MarketSnapshot: ...


@dataclass(frozen=True)
class CollectedMarketData:
    """An archived snapshot plus the complete deterministic validation decision."""

    snapshot: MarketSnapshot
    report: MarketDataValidationReport
    session: UsEquitySession


class MarketDataPipeline:
    """Fetch, validate, and preserve a full option chain without exposing raw provider payloads."""

    def __init__(
        self,
        source: FullChainSource,
        validator: MarketDataValidator,
        archive: SnapshotArchive,
        calendar: UsEquityMarketCalendar,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._source = source
        self._validator = validator
        self._archive = archive
        self._calendar = calendar
        self._clock = clock or (lambda: datetime.now(UTC))

    def collect(self, ticker: str, *, purpose: ValidationPurpose) -> CollectedMarketData:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        snapshot = self._source.fetch_full_option_chain(ticker)
        session = self._calendar.session_at(now)
        report = self._validator.validate(
            snapshot,
            now=now,
            market_is_open=session.market_is_open,
            purpose=purpose,
        )
        self._archive.save_validation(
            ValidationArchiveRecord(
                snapshot_id=snapshot.id,
                validated_at=now,
                purpose=purpose,
                market_is_open=session.market_is_open,
                report=report,
            )
        )
        return CollectedMarketData(snapshot=snapshot, report=report, session=session)
