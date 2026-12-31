"""Which alerts a stored Today day and the live quotes raise, as pure functions. They read the
day's calls as `daily.store` stored them and never work a call out again.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from alphapulse.alerts.detail import BigMove, BuyBlocked, DropOutRisk, StopMet
from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily.rule import BuyLater, Facts, MarketOrder
from alphapulse.live import Quote
from alphapulse.picks.charges import Side, charges

# A holding past this rank is near `rule.HOLD_RANK`, where Today sells it.
WATCH_RANK = 50
# A holding this close to the bottom of the pool by traded value is near leaving it.
POOL_EDGE = 20
# A buy this high on the board is worth fresh money when it waits for a slot.
STRONG_RANK = 5
# Why a buy waits that fresh money, or a slot freed by it, would answer.
BLOCKED = frozenset({BuyLater.BOOK_FULL, BuyLater.NO_CASH})
BIG_MOVE_PCT = Decimal(8)
HUNDRED = Decimal(100)
PAISA = Decimal("0.01")


@dataclass(frozen=True)
class Stored:
    """A stored day as the alerts read it."""

    day: rule.Day
    pool: int
    # Each held stock's place in the pool by traded value, by ISIN.
    traded: Mapping[str, int]


def _facts(day: rule.Day) -> dict[str, Facts]:
    return {c.stock.isin: c.facts for c in day.calls if not isinstance(c, rule.NoCall)}


def _near(rank: int | None, place: int | None, pool: int) -> tuple[bool, bool]:
    near_rank = rank is not None and WATCH_RANK < rank <= rule.HOLD_RANK
    near_edge = place is not None and pool > 0 and place > pool - POOL_EDGE
    return near_rank, near_edge


def stops(today: Stored) -> list[StopMet]:
    """Each sale the day makes because the stock's trend turned down at the close."""
    day = today.day
    return [
        StopMet(
            isin=c.stock.isin,
            symbol=c.stock.symbol,
            name=c.stock.name,
            trade_date=day.trade_date,
            prices_session=day.prices_session,
            close=c.facts.close,
            ema50=c.facts.ema50,
            ema200=c.facts.ema200,
            rank=c.facts.rank,
            held=c.held,
            shares=c.order.shares if isinstance(c.order, MarketOrder) else 0,
        )
        for c in day.calls
        if isinstance(c, rule.Sell) and c.facts.trend < 0
    ]


def drop_outs(today: Stored, before: Stored | None) -> list[DropOutRisk]:
    """Each holding the day holds that came near the sell rank or the pool's edge since the
    stored day before. One already near on that day raises nothing again.
    """
    day = today.day
    then = {} if before is None else _facts(before.day)
    found = []
    for c in day.calls:
        if not isinstance(c, rule.Hold):
            continue
        isin = c.stock.isin
        place = today.traded.get(isin)
        near_rank, near_edge = _near(c.facts.rank, place, today.pool)
        was_rank = was_edge = False
        if before is not None and isin in then:
            was_rank, was_edge = _near(then[isin].rank, before.traded.get(isin), before.pool)
        if (near_rank and not was_rank) or (near_edge and not was_edge):
            found.append(
                DropOutRisk(
                    isin=isin,
                    symbol=c.stock.symbol,
                    name=c.stock.name,
                    trade_date=day.trade_date,
                    prices_session=day.prices_session,
                    rank=c.facts.rank,
                    sell_rank=rule.HOLD_RANK,
                    watch_rank=WATCH_RANK,
                    traded_place=place,
                    pool=today.pool,
                    near_rank=near_rank,
                    near_pool_edge=near_edge,
                )
            )
    return found


def _blocked(day: rule.Day) -> dict[str, rule.Buy]:
    return {
        c.stock.isin: c
        for c in day.calls
        if isinstance(c, rule.Buy)
        and isinstance(c.order, BuyLater)
        and c.order in BLOCKED
        and c.facts.rank is not None
        and c.facts.rank <= STRONG_RANK
    }


def blocked_buys(today: Stored, before: Stored | None) -> list[BuyBlocked]:
    """Each buy at `STRONG_RANK` or better that waits for a slot or money, and did not wait so
    on the stored day before, with the fresh money a slot of it takes at the day's limit.
    """
    day = today.day
    waited = set() if before is None else set(_blocked(before.day))
    found = []
    for isin, c in _blocked(day).items():
        if isin in waited or c.facts.rank is None or not isinstance(c.order, BuyLater):
            continue
        shares = rule.slot_shares(day.slot, c.held, c.facts.close, c.limit)
        if shares < 1:
            continue
        amount = shares * c.limit
        needed = (amount + charges(Side.BUY, amount).total).quantize(PAISA, ROUND_HALF_EVEN)
        found.append(
            BuyBlocked(
                isin=isin,
                symbol=c.stock.symbol,
                name=c.stock.name,
                trade_date=day.trade_date,
                rank=c.facts.rank,
                why=c.order.value,
                limit=c.limit,
                shares=shares,
                money_needed=needed,
                slots=rule.SLOTS,
            )
        )
    return found


@dataclass(frozen=True)
class Holding:
    isin: str
    symbol: str
    name: str


def big_moves(
    held: Iterable[Holding],
    quotes: Mapping[str, Quote],
    day: date,
    moved: frozenset[str] = frozenset(),
) -> list[BigMove]:
    """Each holding whose trade of `day` is `BIG_MOVE_PCT` or more from the previous close.
    A quote from an earlier day says nothing of today, and a stock in `moved`, ex a split,
    bonus or demerger today, has a previous close on another basis, so neither raises one.
    """
    found = []
    for h in held:
        quote = quotes.get(h.isin)
        if quote is None or h.isin in moved:
            continue
        base, at = quote.previous_close, quote.traded_at
        if base is None or base <= 0 or at is None or at.astimezone(IST).date() != day:
            continue
        change = ((quote.price / base - 1) * HUNDRED).quantize(PAISA, ROUND_HALF_EVEN)
        if abs(change) < BIG_MOVE_PCT:
            continue
        found.append(
            BigMove(
                isin=h.isin,
                symbol=h.symbol,
                name=h.name,
                day=day,
                price=quote.price,
                previous_close=base,
                change_pct=change,
                threshold_pct=BIG_MOVE_PCT,
            )
        )
    return found
