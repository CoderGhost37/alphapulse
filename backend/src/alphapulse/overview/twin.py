"""The index twin: the same rupees, on the same days, in a Nifty 50 index fund. Pure.

Each flow is signed as the Holdings XIRR signs it: money put in is negative, money taken out
positive. A flow into the holdings buys the twin units of the Nifty 50 price index at the latest
close on or before its day; a flow out sells units worth its rupees at that close. A sale can
take out more than the twin holds when the holdings beat the index, and the twin's units then go
below zero: it owes what the holdings made beyond it, so the two stay comparable rupee for rupee.

Dividends are left out on both sides, and an index fund's yearly cost is not taken off.
"""

import bisect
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
    """The twin on one index session: the rupees put in so far, net of what came out, and what
    its units were worth at that session's close.
    """

    day: date
    put_in: Decimal
    value: Decimal


@dataclass(frozen=True)
class Twin:
    put_in: Decimal
    value: Decimal
    # The index close the value is at.
    as_of: date
    # The last session of each month from the first flow's, then the latest session.
    points: tuple[Point, ...]


@dataclass(frozen=True)
class NoTwin:
    reason: str


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, ROUND_HALF_EVEN)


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
    units = ZERO
    put_in = ZERO
    points: list[Point] = []
    start = bisect.bisect_right(days, first) - 1
    shown = [k for k in _shown_on(closes) if k >= start]
    flow_at = 0
    with localcontext() as context:
        context.prec = 60
        for k in shown:
            while flow_at < len(ordered) and ordered[flow_at][0] < (
                days[k + 1] if k + 1 < len(days) else date.max
            ):
                day, amount = ordered[flow_at]
                close = closes[bisect.bisect_right(days, day) - 1].close
                units -= amount / close
                put_in -= amount
                flow_at += 1
            points.append(Point(days[k], _money(put_in), _money(units * closes[k].close)))
    latest = points[-1]
    return Twin(put_in=latest.put_in, value=latest.value, as_of=latest.day, points=tuple(points))
