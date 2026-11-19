"""NSE's holidays and special sessions from Upstox's holiday list, loaded into the calendar.

Upstox lists every exchange's departures from its regular session in one list. A day NSE is
closed is a holiday, and a day NSE opens at other than its regular weekday hours, such as Budget
Day on a Sunday or Muhurat trading, is a special session. Every other entry, such as a
settlement holiday on which NSE trades as usual, leaves the calendar alone and is counted.

Each year in the list is loaded whole, unless another source, such as a list Kushagra imported
by hand, already loaded that year.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar import Calendar, CalendarEntry, Holiday, SpecialSession
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import MarketCalendarYear
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox.client import HolidayList, MarketHoliday, UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxResponseError

log = logging.getLogger(__name__)

ARTIFACT_TYPE = "application/json"
NSE = "NSE"
_WEEKDAYS = Calendar.of()


@dataclass(frozen=True)
class NseDays:
    entries: tuple[CalendarEntry, ...]
    # Entries that leave NSE's regular session alone, by Upstox's holiday type.
    skipped: Mapping[str, int]


def _nse_entry(holiday: MarketHoliday) -> CalendarEntry | None:
    hours = holiday.hours.get(NSE)
    if NSE in holiday.closed:
        if hours:
            raise UpstoxResponseError(f"{holiday.day} lists NSE as both closed and open")
        return Holiday(holiday.day, holiday.description)
    if hours is None:
        return None
    opens, closes = hours
    regular = _WEEKDAYS.session(holiday.day)
    if regular and (regular.opens_at, regular.closes_at) == (opens, closes):
        return None
    if opens.astimezone(IST).date() != holiday.day or closes <= opens:
        raise UpstoxResponseError(f"{holiday.day} opens NSE from {opens} to {closes}")
    return SpecialSession(holiday.day, holiday.description, opens, closes)


def nse_days(holidays: Sequence[MarketHoliday]) -> NseDays:
    entries: list[CalendarEntry] = []
    skipped: Counter[str] = Counter()
    for holiday in holidays:
        entry = _nse_entry(holiday)
        if entry is None:
            skipped[holiday.holiday_type] += 1
        else:
            entries.append(entry)
    return NseDays(tuple(entries), dict(skipped))


def load_holidays(session: Session, store: RawStore, listing: HolidayList, now: datetime) -> int:
    store.put(
        session,
        source=Source.UPSTOX,
        name=f"GET {listing.path}",
        content=listing.body,
        content_type=ARTIFACT_TYPE,
        fetched_at=now,
    )
    days = nse_days(listing.holidays)
    by_year: defaultdict[int, list[CalendarEntry]] = defaultdict(list)
    for entry in days.entries:
        by_year[entry.day.year].append(entry)
    held = dict(
        session.execute(
            select(MarketCalendarYear.year, MarketCalendarYear.source).where(
                MarketCalendarYear.year.in_(by_year), MarketCalendarYear.source != Source.UPSTOX
            )
        ).all()
    )
    for year, source in sorted(held.items()):
        log.warning(
            "Upstox holidays not loaded for a year another source loaded",
            extra={"year": year, "source": source},
        )
    written = sum(
        import_holiday_list(session, year, entries, Source.UPSTOX, now)
        for year, entries in sorted(by_year.items())
        if year not in held
    )
    log.info(
        "Upstox holidays loaded",
        extra={
            "years": sorted(year for year in by_year if year not in held),
            "kept_from_other_source": sorted(held),
            "holidays": sum(isinstance(e, Holiday) for e in days.entries),
            "special_sessions": sum(isinstance(e, SpecialSession) for e in days.entries),
            "skipped": days.skipped,
            "rows": written,
        },
    )
    return written


def load_from(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    return load_holidays(context.session, store, client.market_holidays(), context.started_at)


def upstox_holidays(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return load_from(context, client, RawStore(settings.raw_data_dir))
