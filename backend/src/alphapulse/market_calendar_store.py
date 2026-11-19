"""Loads the calendar from Postgres and writes holiday data into it.

A row Kushagra enters by hand (`source = manual`) wins over an imported one for the same day,
so a later sync never silently undoes a correction. An import replaces only its own source's
rows for that year.
"""

import csv
import io
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, time

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar, CalendarEntry, Holiday, SpecialSession
from alphapulse.models import MarketCalendarYear, MarketDay
from alphapulse.models.enums import MarketDayKind, Source


def load_calendar(session: Session) -> Calendar:
    entries: list[CalendarEntry] = []
    for row in session.scalars(select(MarketDay)):
        if row.opens_at and row.closes_at:
            entries.append(SpecialSession(row.day, row.description, row.opens_at, row.closes_at))
        else:
            entries.append(Holiday(row.day, row.description))
    return Calendar.of(entries, session.scalars(select(MarketCalendarYear.year)))


def import_holiday_list(
    session: Session,
    year: int,
    entries: Sequence[CalendarEntry],
    source: Source,
    fetched_at: datetime,
) -> int:
    """Load `year`'s full list of holidays and special sessions. Returns the days changed, so
    loading the list already stored writes nothing and keeps its `fetched_at`.
    """
    if outside := sorted({e.day for e in entries if e.day.year != year}):
        raise ValueError(f"days outside {year}: {', '.join(map(str, outside))}")
    if repeated := sorted(day for day, n in Counter(e.day for e in entries).items() if n > 1):
        raise ValueError(f"days listed twice: {', '.join(map(str, repeated))}")

    stored = {
        row.day: row
        for row in session.scalars(
            select(MarketDay).where(MarketDay.day.between(date(year, 1, 1), date(year, 12, 31)))
        )
    }
    listed = {entry.day for entry in entries}
    gone = [day for day, row in stored.items() if row.source == source and day not in listed]
    changed = [entry for entry in entries if _differs(stored.get(entry.day), entry, source)]
    if gone:
        session.execute(delete(MarketDay).where(MarketDay.day.in_(gone)))
    written = len(gone) + (_upsert(session, changed, source, fetched_at) if changed else 0)
    loaded = session.get(MarketCalendarYear, year)
    if written or loaded is None or loaded.source != source:
        loaded_now = {"source": source, "fetched_at": fetched_at}
        session.execute(
            insert(MarketCalendarYear)
            .values(year=year, **loaded_now)
            .on_conflict_do_update(index_elements=[MarketCalendarYear.year], set_=loaded_now)
        )
    return written


def _differs(row: MarketDay | None, entry: CalendarEntry, source: Source) -> bool:
    if row is None:
        return True
    if row.source == Source.MANUAL and source != Source.MANUAL:
        return False
    hours = (entry.opens_at, entry.closes_at) if isinstance(entry, SpecialSession) else (None, None)
    return (row.source, row.description, (row.opens_at, row.closes_at)) != (
        source,
        entry.description,
        hours,
    )


def set_market_day(session: Session, entry: CalendarEntry, entered_at: datetime) -> None:
    """Record one day by hand. It replaces whatever that day held."""
    _upsert(session, [entry], Source.MANUAL, entered_at)


def delete_market_day(session: Session, day: date) -> bool:
    deleted = session.execute(
        delete(MarketDay).where(MarketDay.day == day).returning(MarketDay.day)
    )
    return deleted.first() is not None


def _upsert(
    session: Session, entries: Sequence[CalendarEntry], source: Source, fetched_at: datetime
) -> int:
    rows = [
        {
            "day": entry.day,
            "kind": MarketDayKind.HOLIDAY
            if isinstance(entry, Holiday)
            else MarketDayKind.SPECIAL_SESSION,
            "description": entry.description,
            "opens_at": entry.opens_at if isinstance(entry, SpecialSession) else None,
            "closes_at": entry.closes_at if isinstance(entry, SpecialSession) else None,
            "source": source,
            "fetched_at": fetched_at,
        }
        for entry in entries
    ]
    statement = insert(MarketDay).values(rows)
    replaced = {key: statement.excluded[key] for key in rows[0] if key != "day"}
    statement = statement.on_conflict_do_update(
        index_elements=[MarketDay.day],
        set_=replaced,
        where=or_(MarketDay.source != Source.MANUAL, statement.excluded.source == Source.MANUAL),
    )
    return len(session.execute(statement.returning(MarketDay.day)).all())


CSV_COLUMNS = ("date", "description", "opens", "closes")


def parse_holiday_csv(text: str) -> list[CalendarEntry]:
    """Parse `date,description,opens,closes` rows. Times are IST `HH:MM`; blank means holiday."""
    reader = csv.DictReader(io.StringIO(text))
    if tuple(reader.fieldnames or ()) != CSV_COLUMNS:
        raise ValueError(f"expected the header {','.join(CSV_COLUMNS)}")
    entries: list[CalendarEntry] = []
    for row in reader:
        try:
            day = date.fromisoformat(row["date"].strip())
            opens, closes = row["opens"].strip(), row["closes"].strip()
            description = row["description"].strip()
            if not opens and not closes:
                entries.append(Holiday(day, description))
            else:
                entries.append(
                    SpecialSession(
                        day,
                        description,
                        datetime.combine(day, time.fromisoformat(opens), IST),
                        datetime.combine(day, time.fromisoformat(closes), IST),
                    )
                )
        except ValueError as error:
            raise ValueError(f"line {reader.line_num}: {error}") from error
    return entries
