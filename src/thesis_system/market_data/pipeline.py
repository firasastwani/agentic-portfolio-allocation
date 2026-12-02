"""The deterministic collection boundary used before any market data reaches reasoning."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from thesis_system.config import MarketDataValidationConfig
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

    def option_review_deadline(
        self, snapshot: MarketSnapshot, contract_symbol: str, now: datetime
    ) -> datetime | None:
        session = self._calendar.session_at(now)
        if not session.market_is_open or session.closes_at is None:
            return None
        report = self._validator.validate(snapshot, now=now, market_is_open=True, purpose="pricing")
        rows = [q for q in snapshot.option_chain if q.contract_symbol == contract_symbol]
        if (
            not report.usable_for_pricing
            or contract_symbol not in report.usable_contract_symbols
            or len(rows) != 1
            or rows[0].expiry <= now.date()
        ):
            return None
        deadline = min(
            session.closes_at,
            self._validator.quote_deadline(snapshot.underlying.provenance.as_of),
            self._validator.quote_deadline(rows[0].provenance.as_of),
        )
        return deadline if now < deadline else None

    def verified_archive_hash(
        self, snapshot: MarketSnapshot, report: MarketDataValidationReport
    ) -> str:
        return self._archive.verify(snapshot, report)

    @property
    def validation_policy(self) -> MarketDataValidationConfig:
        return self._validator.policy

    def current_for_pricing(self, snapshot: MarketSnapshot, now: datetime) -> bool:
        session = self._calendar.session_at(now)
        report = self._validator.validate(
            snapshot, now=now, market_is_open=session.market_is_open, purpose="pricing"
        )
        return session.market_is_open and report.usable_for_pricing

    def pricing_symbols(self, snapshot: MarketSnapshot, now: datetime) -> set[str]:
        session = self._calendar.session_at(now)
        report = self._validator.validate(
            snapshot, now=now, market_is_open=session.market_is_open, purpose="pricing"
        )
        if not session.market_is_open or not report.usable_for_pricing:
            return set()
        return set(report.usable_contract_symbols)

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
