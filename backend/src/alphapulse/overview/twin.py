"""The index twin: the same rupees, on the same days, in the Nifty 50 price index. Pure.

Each flow is signed as the Holdings XIRR signs it: money put in is negative, money taken out
positive. A flow into the holdings buys the twin units of the index at the latest close on or
before its day; a flow out sells units worth its rupees at that close. The twin never sells
more than it holds: when he takes out more than the twin is worth that day, it pays out all it
has and the rest is short, what he took out beyond what the index would have had. The two are
then compared with what each paid out counted, so they stay like with like.

A flow counts in the month it happened, even when it is priced at the close of the month
before, as a buy on a Saturday the 1st is.

Dividends are not in the index, and an index fund's yearly cost is not taken off.
"""

import bisect
import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext

MONEY = Decimal("0.01")
ZERO = Decimal(0)


@dataclass(frozen=True)
class Close:
    day: date
    close: Decimal


@dataclass(frozen=True)
class Point:
    """The twin at one index close: the rupees put in so far, net of what he took out, and
    what its units were worth at that close.
    """

    day: date
    put_in: Decimal
    value: Decimal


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
    # The last close of each month from the first flow's, then the latest close.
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


def index_twin(flows: Sequence[tuple[date, Decimal]], closes: Sequence[Close]) -> Twin | NoTwin:
    """`flows` are `(day, signed rupees)`; `closes` are the index's daily closes, oldest first."""
    if not flows:
        return NoTwin("No trade is in the ledger yet, so there is nothing to compare.")
    if not closes:
        return NoTwin("No Nifty 50 close is stored yet.")
    ordered = sorted(flows, key=lambda flow: flow[0])
    days = [close.day for close in closes]
    first = ordered[0][0]
    if first < days[0]:
        return NoTwin(
            f"The first trade is on {first.isoformat()}, before the first stored Nifty 50 close "
            f"on {days[0].isoformat()}."
        )
    units = bought = taken_out = paid_out = ZERO
    short_since: date | None = None
    points: list[Point] = []
    start = bisect.bisect_right(days, first) - 1
    shown = [k for k in _shown_on(closes) if k >= start]
    flow_at = 0
    with localcontext() as context:
        context.prec = 60
        for at, k in enumerate(shown):
            last = at == len(shown) - 1
            cutoff = _month_end(days[k])
            while flow_at < len(ordered) and (last or ordered[flow_at][0] <= cutoff):
                day, amount = ordered[flow_at]
                close = closes[bisect.bisect_right(days, day) - 1].close
                if amount < 0:
                    bought -= amount
                    units -= amount / close
                else:
                    taken_out += amount
                    worth = units * close
                    if amount <= worth:
                        units -= amount / close
                        paid_out += amount
                    else:
                        paid_out += worth
                        units = ZERO
                        short_since = short_since or day
                flow_at += 1
            points.append(
                Point(days[k], _money(bought - taken_out), _money(units * closes[k].close))
            )
    latest = points[-1]
    return Twin(
        bought=_money(bought),
        taken_out=_money(taken_out),
        paid_out=_money(paid_out),
        value=latest.value,
        as_of=latest.day,
        points=tuple(points),
        short_since=short_since,
    )
