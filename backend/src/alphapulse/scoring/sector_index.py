"""Each funnel sector's own market-cap-weighted index, built from its Nifty 500 members' daily
bars, and the Nifty 500's own closes as the benchmark.

AlphaPulse has no share counts. The AMFI list in use gives each company's average market cap
over six months, and Upstox's closes are adjusted for splits and bonuses, so a member's units
are its average cap divided by its mean close over the same six months: constant implied
shares, in crore per rupee of price. A sector's level on a day is the sum of units times close
over its members, so its return between two days is a buy-and-hold index on those shares.
"""

import calendar
import decimal
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, DateTime, Integer, and_, column, func, or_, select, true, values
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import (
    CapListEntry,
    IndexBar,
    IndexMembership,
    Instrument,
    InstrumentSector,
    PriceBar,
)
from alphapulse.models.enums import Timeframe
from alphapulse.universe.caps import Capture, selected
from alphapulse.universe.importer import NIFTY_500

# A close older than this many calendar days before the day asked is no close for that day.
STALE_DAYS = 7
# Enough digits for a ratio of sums of `Crore` (24 places) and `Price` values.
PRECISION = 60


@dataclass(frozen=True)
class Moment:
    """When a factor reader looks. `market` is the moment its closes, windows and month ends
    are read at; `stored` is what the database held then: the index members, the AMFI list in
    use and the statements stored by then. A research run reads both at its own moment. A
    backtest reads a past market with what is stored now, so today's members in their current
    sectors stand in for the past.
    """

    market: datetime
    stored: datetime

    @classmethod
    def at(cls, now: datetime) -> "Moment":
        return cls(now, now)


@dataclass(frozen=True)
class Member:
    instrument_id: int
    sector_code: str
    # Crore per rupee of price. None when the member is not on the list in use or has no bar in
    # the list's six months.
    units: Decimal | None


@dataclass(frozen=True)
class Basket:
    """The index's members on a day, in their current sectors, weighted by the list in use."""

    cap_list: Capture | None
    members: tuple[Member, ...]

    def in_sector(self, sector_code: str) -> list[Member]:
        return [member for member in self.members if member.sector_code == sector_code]


@dataclass(frozen=True)
class Close:
    # The session the close is from: the day asked or up to `STALE_DAYS` before it.
    day: date
    close: Decimal


@dataclass(frozen=True)
class SectorGrowth:
    # The level at the end over the level at the start, unrounded.
    ratio: Decimal
    members: int


@dataclass(frozen=True)
class SectorReturn:
    # Percent, unrounded.
    percent: Decimal
    members: int


def months_before(day: date, months: int) -> date:
    """The same day of the month `months` earlier, or that month's last day when it is shorter."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def months_after(day: date, months: int) -> date:
    """The same day of the month `months` later, or that month's last day when it is shorter."""
    return months_before(day, -months)


def cap_period(period_end: date) -> tuple[date, date]:
    """The first and last day of the six months a list's averages cover."""
    return months_before(period_end + timedelta(days=1), 6), period_end


def _ist_midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=IST)


def basket(session: Session, *, at: datetime, index_code: str = NIFTY_500) -> Basket:
    day = at.astimezone(IST).date()
    rows = session.execute(
        select(Instrument.id, Instrument.isin, InstrumentSector.sector_code)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .where(
            IndexMembership.index_code == index_code,
            IndexMembership.valid_from <= day,
            or_(IndexMembership.valid_to.is_(None), IndexMembership.valid_to > day),
        )
        .order_by(Instrument.id)
    ).all()
    in_use = selected(session, at=at)
    units: dict[int, Decimal] = {}
    if in_use is not None:
        averages = dict(
            session.execute(
                select(CapListEntry.isin, CapListEntry.average_crore).where(
                    CapListEntry.list_id == in_use.list_id,
                    CapListEntry.isin.in_([isin for _, isin, _ in rows]),
                )
            ).all()
        )
        listed = {
            instrument_id: averages[isin] for instrument_id, isin, _ in rows if isin in averages
        }
        first, last = cap_period(in_use.period_end)
        sums = session.execute(
            select(PriceBar.instrument_id, func.sum(PriceBar.close), func.count())
            .where(
                PriceBar.instrument_id.in_(listed),
                PriceBar.timeframe == Timeframe.DAY,
                PriceBar.starts_at >= _ist_midnight(first),
                PriceBar.starts_at < _ist_midnight(last + timedelta(days=1)),
            )
            .group_by(PriceBar.instrument_id)
        ).all()
        with decimal.localcontext(prec=PRECISION):
            units = {
                instrument_id: listed[instrument_id] * count / total
                for instrument_id, total, count in sums
            }
    return Basket(
        in_use,
        tuple(
            Member(instrument_id, sector_code, units.get(instrument_id))
            for instrument_id, _, sector_code in rows
        ),
    )


def member_closes(
    session: Session, instrument_ids: Collection[int], days: Collection[date]
) -> dict[date, dict[int, Close]]:
    """Each member's close for each day: its latest bar on or before it, within `STALE_DAYS`."""
    found: dict[date, dict[int, Close]] = {day: {} for day in days}
    if not instrument_ids or not days:
        return found
    asked = values(
        column("day", Date),
        column("since", DateTime(timezone=True)),
        column("through", DateTime(timezone=True)),
        name="asked",
    ).data(
        [
            (
                day,
                _ist_midnight(day - timedelta(days=STALE_DAYS)),
                _ist_midnight(day + timedelta(1)),
            )
            for day in found
        ]
    )
    ranked = (
        select(
            asked.c.day,
            PriceBar.instrument_id,
            PriceBar.starts_at,
            PriceBar.close,
            func.row_number()
            .over(
                partition_by=(asked.c.day, PriceBar.instrument_id),
                order_by=PriceBar.starts_at.desc(),
            )
            .label("newest"),
        )
        .select_from(asked)
        .join(
            PriceBar,
            and_(PriceBar.starts_at >= asked.c.since, PriceBar.starts_at < asked.c.through),
        )
        .where(PriceBar.instrument_id.in_(instrument_ids), PriceBar.timeframe == Timeframe.DAY)
        .subquery()
    )
    rows = session.execute(
        select(ranked.c.day, ranked.c.instrument_id, ranked.c.starts_at, ranked.c.close).where(
            ranked.c.newest == 1
        )
    ).all()
    for day, instrument_id, starts_at, close in rows:
        found[day][instrument_id] = Close(starts_at.astimezone(IST).date(), close)
    return found


def above_average(session: Session, closes: Mapping[int, Close], sessions: int) -> dict[int, bool]:
    """Whether each member's close is strictly above the mean of the `sessions` daily closes
    ending with it. A member with fewer bars up to its close is left out.
    """
    if not closes:
        return {}
    asked = values(
        column("instrument_id", Integer), column("through", DateTime(timezone=True)), name="asked"
    ).data(
        [
            (instrument_id, _ist_midnight(close.day + timedelta(days=1)))
            for instrument_id, close in closes.items()
        ]
    )
    window = (
        select(PriceBar.close)
        .where(
            PriceBar.instrument_id == asked.c.instrument_id,
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at < asked.c.through,
        )
        .order_by(PriceBar.starts_at.desc())
        .limit(sessions)
        .lateral()
    )
    rows = session.execute(
        select(asked.c.instrument_id, func.sum(window.c.close), func.count())
        .select_from(asked.join(window, true()))
        .group_by(asked.c.instrument_id)
    ).all()
    with decimal.localcontext(prec=PRECISION):
        return {
            instrument_id: closes[instrument_id].close * sessions > total
            for instrument_id, total, count in rows
            if count == sessions
        }


def index_close(session: Session, day: date, index_code: str = NIFTY_500) -> Close | None:
    """The index's close for `day`, by the same rule as a member's."""
    found = session.execute(
        select(IndexBar.day, IndexBar.close)
        .where(
            IndexBar.index_code == index_code,
            IndexBar.day <= day,
            IndexBar.day >= day - timedelta(days=STALE_DAYS),
        )
        .order_by(IndexBar.day.desc())
        .limit(1)
    ).one_or_none()
    return None if found is None else Close(found.day, found.close)


def sector_growth(
    members: Iterable[Member], start: Mapping[int, Close], end: Mapping[int, Close]
) -> SectorGrowth | None:
    """The sector's level at `end` over its level at `start`, over the members with units and a
    close at both. None when no member has all three.
    """
    used = [
        (member.units, start[member.instrument_id].close, end[member.instrument_id].close)
        for member in members
        if member.units is not None
        and member.instrument_id in start
        and member.instrument_id in end
    ]
    if not used:
        return None
    with decimal.localcontext(prec=PRECISION):
        before = sum((units * close for units, close, _ in used), Decimal(0))
        after = sum((units * close for units, _, close in used), Decimal(0))
        return SectorGrowth(after / before, len(used))


def sector_return(
    members: Iterable[Member], start: Mapping[int, Close], end: Mapping[int, Close]
) -> SectorReturn | None:
    """The return from `start` to `end` by the rule of `sector_growth`."""
    found = sector_growth(members, start, end)
    if found is None:
        return None
    with decimal.localcontext(prec=PRECISION):
        return SectorReturn((found.ratio - 1) * 100, found.members)


def index_return(start: Close | None, end: Close | None) -> Decimal | None:
    """Percent, unrounded. None without a close at both ends."""
    if start is None or end is None:
        return None
    with decimal.localcontext(prec=PRECISION):
        return (end.close / start.close - 1) * 100
