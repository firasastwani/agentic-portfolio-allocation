"""US equity regular-session detection backed by the XNYS exchange calendar.

Market-data validation must receive a session decision from code rather than infer it from a
quote timestamp.  ``exchange_calendars`` includes NYSE holidays, one-off closures, daylight
saving changes, and scheduled early closes.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime

import exchange_calendars as xcals


@dataclass(frozen=True)
class UsEquitySession:
    """The regular NYSE session containing a requested instant, if any."""

    market_is_open: bool
    session_date: date | None
    opens_at: datetime | None
    closes_at: datetime | None


class UsEquityMarketCalendar:
    """Determines whether the regular US equity market is open at an aware instant."""

    def __init__(self) -> None:
        self._calendar = xcals.get_calendar("XNYS")

    def session_at(self, now: datetime) -> UsEquitySession:
        """Return regular-session status, including the actual close on shortened sessions.

        Pre-market, after-hours, weekends, and exchange holidays are closed for pricing.  The
        returned UTC bounds let callers explain the decision without duplicating calendar logic.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must include a timezone")

        instant = now.astimezone(UTC)
        session = self._calendar.minute_to_session(
            instant.replace(second=0, microsecond=0), direction="previous"
        )
        session_date = session.date()
        opens_at = self._calendar.session_open(session).to_pydatetime()
        closes_at = self._calendar.session_close(session).to_pydatetime()
        return UsEquitySession(
            market_is_open=opens_at <= instant < closes_at,
            session_date=session_date,
            opens_at=opens_at,
            closes_at=closes_at,
        )
