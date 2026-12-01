from datetime import UTC, datetime

import pytest

from thesis_system.market_data.session import UsEquityMarketCalendar


@pytest.fixture
def calendar() -> UsEquityMarketCalendar:
    return UsEquityMarketCalendar()


def test_regular_session_boundaries_are_open_at_open_and_closed_at_close(
    calendar: UsEquityMarketCalendar,
) -> None:
    assert calendar.session_at(datetime(2026, 11, 30, 14, 30, tzinfo=UTC)).market_is_open
    assert not calendar.session_at(datetime(2026, 11, 30, 21, 0, tzinfo=UTC)).market_is_open


def test_thanksgiving_is_closed(calendar: UsEquityMarketCalendar) -> None:
    assert not calendar.session_at(datetime(2026, 11, 26, 16, 0, tzinfo=UTC)).market_is_open


def test_day_after_thanksgiving_uses_early_close(calendar: UsEquityMarketCalendar) -> None:
    assert calendar.session_at(datetime(2026, 11, 27, 17, 59, tzinfo=UTC)).market_is_open
    session = calendar.session_at(datetime(2026, 11, 27, 18, 0, tzinfo=UTC))
    assert not session.market_is_open
    assert session.closes_at == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)


def test_naive_time_is_rejected(calendar: UsEquityMarketCalendar) -> None:
    with pytest.raises(ValueError, match="timezone"):
        calendar.session_at(datetime(2026, 11, 30, 14, 30))
