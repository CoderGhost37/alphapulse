"""The day's change of each held position: its quantity times the latest stored close or NAV
less the one stored before it, and the change in total over the holdings that have one.

A holding counts only when its latest price is not stale, so a price more than 7 days old never
passes its last move off as today's. Closes are adjusted for splits and bonuses, so the two
closes are on one basis. The quantity is today's, so a position bought or sold since the earlier
price moves with the whole quantity, as a broker's day change does.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_EVEN, Decimal, localcontext

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.valuation import HoldingValue, PriceKind, money
from alphapulse.ledger.rebuild import day_text
from alphapulse.models import Instrument, NavSnapshot, PriceBar
from alphapulse.models.enums import Timeframe

PERCENT = Decimal("0.0001")


@dataclass(frozen=True)
class DayChange:
    previous: Decimal
    previous_day: date
    amount: Decimal
    percent: Decimal | None


@dataclass(frozen=True)
class DayChangeTotal:
    amount: Decimal | None
    percent: Decimal | None
    counted: int
    # Held positions with no day change: no price, a stale one, or nothing stored before it.
    left_out: int


def _percent(part: Decimal, whole: Decimal) -> Decimal | None:
    if whole == 0:
        return None
    with localcontext() as context:
        context.prec = 60
        return (part / whole * 100).quantize(PERCENT, ROUND_HALF_EVEN)


def _closes_before(session: Session, latest: dict[int, date]) -> dict[int, tuple[date, Decimal]]:
    """Each instrument's newest daily close before the session of its latest one. Nothing is
    stored between an instrument's latest close and the newest of all, so the answer is one of
    its two newest rows before that.
    """
    if not latest:
        return {}
    newest = func.row_number().over(
        partition_by=PriceBar.instrument_id, order_by=PriceBar.starts_at.desc()
    )
    earliest = min(latest.values())
    ranked = (
        select(PriceBar.instrument_id, PriceBar.starts_at, PriceBar.close, newest.label("rank"))
        .where(
            PriceBar.instrument_id.in_(latest),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at < datetime.combine(max(latest.values()), time(), IST),
            # Bounds the scan; a gap longer than this leaves the holding without a day change.
            PriceBar.starts_at
            >= datetime.combine(earliest.replace(year=earliest.year - 1), time(), IST),
        )
        .subquery()
    )
    found: dict[int, tuple[date, Decimal]] = {}
    for instrument_id, starts_at, close in session.execute(
        select(ranked.c.instrument_id, ranked.c.starts_at, ranked.c.close)
        .where(ranked.c.rank <= 2)
        .order_by(ranked.c.instrument_id, ranked.c.rank)
    ):
        day = starts_at.astimezone(IST).date()
        if instrument_id not in found and day < latest[instrument_id]:
            found[instrument_id] = (day, close)
    return found


def _navs_before(session: Session, latest: dict[int, date]) -> dict[int, tuple[date, Decimal]]:
    """Each scheme's newest NAV before the date of its latest one."""
    if not latest:
        return {}
    newest = func.row_number().over(
        partition_by=NavSnapshot.scheme_id, order_by=NavSnapshot.nav_date.desc()
    )
    earliest = min(latest.values())
    ranked = (
        select(NavSnapshot.scheme_id, NavSnapshot.nav_date, NavSnapshot.nav, newest.label("rank"))
        .where(
            NavSnapshot.scheme_id.in_(latest),
            NavSnapshot.nav_date < max(latest.values()),
            NavSnapshot.nav_date >= earliest.replace(year=earliest.year - 1),
        )
        .subquery()
    )
    found: dict[int, tuple[date, Decimal]] = {}
    for scheme_id, day, nav in session.execute(
        select(ranked.c.scheme_id, ranked.c.nav_date, ranked.c.nav)
        .where(ranked.c.rank <= 2)
        .order_by(ranked.c.scheme_id, ranked.c.rank)
    ):
        if scheme_id not in found and day < latest[scheme_id]:
            found[scheme_id] = (day, nav)
    return found


def day_changes(session: Session, rows: Iterable[HoldingValue]) -> dict[int, DayChange | str]:
    """Each held row's day change, or why it has none, keyed by `id(row)`."""
    held = [row for row in rows if row.quantity > 0]
    closes = {
        row.target.id: row.price.day
        for row in held
        if row.price is not None and row.price.kind is PriceKind.CLOSE
    }
    navs = {
        row.target.id: row.price.day
        for row in held
        if row.price is not None and row.price.kind is PriceKind.NAV
    }
    before_close = _closes_before(session, closes)
    before_nav = _navs_before(session, navs)
    found: dict[int, DayChange | str] = {}
    for row in held:
        price = row.price
        if price is None:
            found[id(row)] = "There is no price, so there is no day change."
            continue
        if price.stale is not None:
            found[id(row)] = (
                f"The latest price is from {day_text(price.day)}, more than 7 days old, so its "
                "last move is not today's."
            )
            continue
        is_share = isinstance(row.target, Instrument)
        earlier = (before_close if is_share else before_nav).get(row.target.id)
        if earlier is None:
            what = "close" if is_share else "NAV"
            found[id(row)] = (
                f"No {what} is stored in the year before {day_text(price.day)}, so there is "
                "nothing to compare with."
            )
            continue
        day, previous = earlier
        found[id(row)] = DayChange(
            previous=previous,
            previous_day=day,
            amount=money(row.quantity * (price.value - previous)),
            percent=_percent(price.value - previous, previous),
        )
    return found


def total(rows: Sequence[HoldingValue], changes: dict[int, DayChange | str]) -> DayChangeTotal:
    """The day change over the rows that have one, as a percent of their value before it."""
    counted = [
        (row, change)
        for row in rows
        if row.quantity > 0 and isinstance(change := changes.get(id(row)), DayChange)
    ]
    held = sum(1 for row in rows if row.quantity > 0)
    if not counted:
        return DayChangeTotal(None, None, 0, held)
    amount = sum((change.amount for _, change in counted), Decimal(0))
    before = sum((money(row.quantity * change.previous) for row, change in counted), Decimal(0))
    return DayChangeTotal(amount, _percent(amount, before), len(counted), held - len(counted))
