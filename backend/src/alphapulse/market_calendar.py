"""The NSE cash-market calendar in IST, as pure functions of the days loaded from the database.

A weekday trades 09:15 to 15:30 IST and a weekend day is closed, unless a `Holiday` closes the
weekday or a `SpecialSession` opens the day at its own times. For a year with no holiday list
loaded the weekday rule still answers, and `years_missing_holidays` reports the gap.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from alphapulse.clock import IST

REGULAR_OPEN = time(9, 15)
REGULAR_CLOSE = time(15, 30)
# A real calendar never has more than a week without a session. Past a year the data is wrong.
_SEARCH_DAYS = 366


@dataclass(frozen=True)
class Holiday:
    day: date
    description: str


@dataclass(frozen=True)
class SpecialSession:
    day: date
    description: str
    opens_at: datetime
    closes_at: datetime


CalendarEntry = Holiday | SpecialSession


@dataclass(frozen=True)
class MarketSession:
    day: date
    opens_at: datetime
    closes_at: datetime
    # The description of a special session. None for a regular one.
    special: str | None = None


def _ist(at: datetime) -> datetime:
    if at.tzinfo is None:
        raise ValueError(f"naive datetime {at}; pass an aware one")
    return at.astimezone(IST)


@dataclass(frozen=True)
class Calendar:
    entries: Mapping[date, CalendarEntry]
    loaded_years: frozenset[int]

    @classmethod
    def of(
        cls, entries: Iterable[CalendarEntry] = (), loaded_years: Iterable[int] = ()
    ) -> "Calendar":
        return cls({entry.day: entry for entry in entries}, frozenset(loaded_years))

    def session(self, day: date) -> MarketSession | None:
        match self.entries.get(day):
            case Holiday():
                return None
            case SpecialSession(description=description, opens_at=opens_at, closes_at=closes_at):
                return MarketSession(day, _ist(opens_at), _ist(closes_at), description)
            case None if day.weekday() < 5:
                return MarketSession(
                    day,
                    datetime.combine(day, REGULAR_OPEN, IST),
                    datetime.combine(day, REGULAR_CLOSE, IST),
                )
            case None:
                return None

    def is_trading_day(self, day: date) -> bool:
        return self.session(day) is not None

    def next_trading_day(self, day: date) -> date:
        """The first trading day after `day`."""
        return self._nearest_session(day, 1).day

    def previous_trading_day(self, day: date) -> date:
        """The last trading day before `day`."""
        return self._nearest_session(day, -1).day

    def _nearest_session(self, day: date, direction: int) -> MarketSession:
        for n in range(1, _SEARCH_DAYS + 1):
            session = self.session(day + timedelta(days=n * direction))
            if session:
                return session
        raise ValueError(f"no trading day within {_SEARCH_DAYS} days of {day}")

    def session_at(self, at: datetime) -> MarketSession | None:
        """The session open at `at`. Open includes the opening minute and excludes the close."""
        local = _ist(at)
        session = self.session(local.date())
        if session and session.opens_at <= local < session.closes_at:
            return session
        return None

    def is_open(self, at: datetime) -> bool:
        return self.session_at(at) is not None

    def next_session(self, at: datetime) -> MarketSession:
        """The session in progress at `at`, or else the next one to open."""
        local = _ist(at)
        today = self.session(local.date())
        if today and local < today.closes_at:
            return today
        return self._nearest_session(local.date(), 1)

    def years_missing_holidays(self, today: date) -> list[int]:
        """This year, and next year once December starts, when their holiday list is absent."""
        years = [today.year, today.year + 1] if today.month == 12 else [today.year]
        return [year for year in years if year not in self.loaded_years]
