"""The index twin: the same rupees, on the same days, in the Nifty 50 price index. Pure.

Each flow is signed as the Holdings XIRR signs it: money put in is negative, money taken out
positive. The twin works a day at a time at the latest index close on or before that day. A
day's money in funds the day's money out first, whatever order the trades were entered in:
what is left over in buys units, and what is left over out sells units worth it. The twin never
sells more than it holds: when he takes out more than it is worth that day, it pays out all it
has and the rest is short, what he took out beyond what the index would have had. The two are
then compared with what each paid out counted, so they stay like with like.

Each month's point is at its last close and counts the flows of that whole month, so a flow
counts in the month it happened, even when it is priced at the close of the month before, as a
buy on a Saturday the 1st is. The point at the latest close counts only the flows up to that
close: each trade after it, in the same month or later, gets a point of its own, dated by the
trade and priced at that close. A flow whose close is more than `STALE_DAYS` days before it is
not priced: the stored index has a gap there.

Dividends are not in the index, and an index fund's yearly cost is not taken off.
"""

import bisect
import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from itertools import groupby

MONEY = Decimal("0.01")
ZERO = Decimal(0)
# A close more than this many days before a flow is not its price.
STALE_DAYS = 7


@dataclass(frozen=True)
class Close:
    day: date
    close: Decimal


@dataclass(frozen=True)
class Point:
    """The twin at one point: the rupees put in up to `day`, net of what he took out, and what
    its units were worth at the close of `priced_on`.
    """

    day: date
    put_in: Decimal
    value: Decimal
    priced_on: date


@dataclass(frozen=True)
class Twin:
    # Every rupee put in, and every rupee he took out.
    bought: Decimal
    taken_out: Decimal
    # What the twin paid out of `taken_out`: all of it unless it ran short.
    paid_out: Decimal
    value: Decimal
    # The index close the value is at.
    as_of: date
    # The last close of each month from the first flow's, the latest close, then each trade day
    # after it.
    points: tuple[Point, ...]
    # The first day he took out more than the twin was worth. None when it never ran short.
    short_since: date | None

    @property
    def put_in(self) -> Decimal:
        return self.bought - self.taken_out

    @property
    def short(self) -> Decimal:
        return self.taken_out - self.paid_out

    @property
    def gain(self) -> Decimal:
        return self.value + self.paid_out - self.bought


@dataclass(frozen=True)
class NoTwin:
    reason: str


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, ROUND_HALF_EVEN)


def _month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _shown_on(closes: Sequence[Close]) -> list[int]:
    """Positions of the last close of each month, and of the latest close."""
    found = [k for k in range(len(closes) - 1) if closes[k + 1].day.month != closes[k].day.month]
    return [*found, len(closes) - 1]


@dataclass
class _State:
    units: Decimal = ZERO
    bought: Decimal = ZERO
    taken_out: Decimal = ZERO
    paid_out: Decimal = ZERO
    short_since: date | None = None

    def day(self, on: date, amounts: Sequence[Decimal], close: Decimal) -> None:
        money_in = -sum((a for a in amounts if a < 0), ZERO)
        money_out = sum((a for a in amounts if a > 0), ZERO)
        self.bought += money_in
        self.taken_out += money_out
        if money_in >= money_out:
            self.units += (money_in - money_out) / close
            self.paid_out += money_out
            return
        wanted = money_out - money_in
        worth = self.units * close
        if wanted <= worth:
            self.units -= wanted / close
            self.paid_out += money_out
        else:
            self.paid_out += money_in + worth
            self.units = ZERO
            self.short_since = self.short_since or on


def index_twin(
    flows: Sequence[tuple[date, Decimal]], closes: Sequence[Close], name: str = "Nifty 50"
) -> Twin | NoTwin:
    """`flows` are `(day, signed rupees)`; `closes` are the daily closes of the index called
    `name`, oldest first.
    """
    if not flows:
        return NoTwin("No trade is in the ledger yet, so there is nothing to compare.")
    if not closes:
        return NoTwin(f"No {name} close is stored yet.")
    days = [close.day for close in closes]
    ordered = sorted(flows, key=lambda flow: flow[0])
    by_day = [
        (on, [amount for _, amount in group]) for on, group in groupby(ordered, lambda f: f[0])
    ]
    first = by_day[0][0]
    if first < days[0]:
        return NoTwin(
            f"The first trade is on {first.isoformat()}, before the first stored {name} close "
            f"on {days[0].isoformat()}."
        )
    priced: list[tuple[date, list[Decimal], int]] = []
    for on, amounts in by_day:
        at = bisect.bisect_right(days, on) - 1
        if on - days[at] > timedelta(days=STALE_DAYS):
            return NoTwin(
                f"The {name} has no stored close in the {STALE_DAYS} days up to the trade of "
                f"{on.isoformat()}: the one before is of {days[at].isoformat()}."
            )
        priced.append((on, amounts, at))
    state = _State()
    points: list[Point] = []
    shown = [k for k in _shown_on(closes) if k >= priced[0][2]]
    next_flow = 0
    with localcontext() as context:
        context.prec = 60

        def apply_until(cutoff: date) -> None:
            nonlocal next_flow
            while next_flow < len(priced) and priced[next_flow][0] <= cutoff:
                on, amounts, at = priced[next_flow]
                state.day(on, amounts, closes[at].close)
                next_flow += 1

        def point(day: date, at: int) -> None:
            if state.bought == 0 and state.taken_out == 0:
                return
            worth = state.units * closes[at].close
            put_in = state.bought - state.taken_out
            points.append(Point(day, _money(put_in), _money(worth), days[at]))

        latest_close = len(days) - 1
        for k in shown:
            apply_until(days[k] if k == latest_close else _month_end(days[k]))
            point(days[k], k)
        while next_flow < len(priced):
            later = priced[next_flow][0]
            apply_until(later)
            point(later, latest_close)
    latest = points[-1]
    return Twin(
        bought=_money(state.bought),
        taken_out=_money(state.taken_out),
        paid_out=_money(state.paid_out),
        value=latest.value,
        as_of=latest.priced_on,
        points=tuple(points),
        short_since=state.short_since,
    )
