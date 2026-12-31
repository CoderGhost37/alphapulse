"""Which alerts a stored Today day and the live quotes raise, as pure functions. They read the
day's calls as `daily.store` stored them and never work a call out again.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from alphapulse.alerts.detail import BigMove, BuyBlocked, DayAlert, DropOutRisk, StopMet
from alphapulse.clock import IST
from alphapulse.daily import rule
from alphapulse.daily.rule import BuyLater, MarketOrder
from alphapulse.live import Quote
from alphapulse.market_calendar import MarketSession
from alphapulse.picks.charges import Side, charges

# A holding past this rank is near `rule.HOLD_RANK`, where Today sells it.
WATCH_RANK = 50
# A holding this close to the bottom of the pool by traded value is near leaving it.
POOL_EDGE = 20
# A buy this high on the board is worth fresh money when it waits for a slot.
STRONG_RANK = 5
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


def drop_outs(today: Stored) -> list[DropOutRisk]:
    """Each holding the day keeps, topped up or not, near the sell rank or the pool's edge."""
    day = today.day
    found = []
    for c in day.calls:
        if not (isinstance(c, rule.Hold) or (isinstance(c, rule.Buy) and c.held > 0)):
            continue
        place = today.traded.get(c.stock.isin)
        near_rank, near_edge = _near(c.facts.rank, place, today.pool)
        if near_rank or near_edge:
            found.append(
                DropOutRisk(
                    isin=c.stock.isin,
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


def blocked_buys(today: Stored) -> list[BuyBlocked]:
    """Each buy at `STRONG_RANK` or better that waits because every slot is taken, with what one
    more slot of it costs at the day's limit. Not a cash shortfall: the rule places a buy
    whatever his cash, which no process can read, since Groww does not give it and what he types
    in Today's Cash to deploy stays in that page.
    """
    day = today.day
    found = []
    for c in day.calls:
        if not isinstance(c, rule.Buy) or not isinstance(c.order, BuyLater):
            continue
        rank = c.facts.rank
        if c.order is not BuyLater.BOOK_FULL or rank is None or rank > STRONG_RANK:
            continue
        shares = rule.slot_shares(day.slot, c.held, c.facts.close, c.limit)
        if shares < 1:
            continue
        amount = shares * c.limit
        needed = (amount + charges(Side.BUY, amount).total).quantize(PAISA, ROUND_HALF_EVEN)
        found.append(
            BuyBlocked(
                isin=c.stock.isin,
                symbol=c.stock.symbol,
                name=c.stock.name,
                trade_date=day.trade_date,
                rank=rank,
                why=c.order.value,
                limit=c.limit,
                shares=shares,
                money_needed=needed,
                slots=rule.SLOTS,
            )
        )
    return found


def from_day(today: Stored) -> list[DayAlert]:
    """Everything the day shows that is worth an alert, new or not."""
    return [*stops(today), *drop_outs(today), *blocked_buys(today)]


@dataclass(frozen=True)
class Holding:
    isin: str
    symbol: str
    name: str


def big_moves(
    held: Iterable[Holding],
    quotes: Mapping[str, Quote],
    session: MarketSession,
    moved: frozenset[str] = frozenset(),
) -> list[BigMove]:
    """Each holding whose trade in `session` is `BIG_MOVE_PCT` or more from the previous close,
    or at a circuit limit as the feed read it. A trade of another day, before the open or after
    the close raises none, except that a stock can lock at its circuit in the pre-open and not
    trade again. A stock at a circuit is told without its change when the previous close is not
    known. One in `moved`, ex a split, bonus or demerger today, has a previous close on another
    basis and raises none.
    """
    found = []
    for h in held:
        quote = quotes.get(h.isin)
        if quote is None or h.isin in moved:
            continue
        at = None if quote.traded_at is None else quote.traded_at.astimezone(IST)
        if at is None or at.date() != session.day or at >= session.closes_at:
            continue
        if at < session.opens_at and quote.circuit is None:
            continue
        base = quote.previous_close
        if base is not None and base <= 0:
            base = None
        change = None if base is None else (quote.price / base - 1) * HUNDRED
        if quote.circuit is None and (change is None or abs(change) < BIG_MOVE_PCT):
            continue
        found.append(
            BigMove(
                isin=h.isin,
                symbol=h.symbol,
                name=h.name,
                day=session.day,
                price=quote.price,
                previous_close=base,
                change_pct=None if change is None else change.quantize(PAISA, ROUND_HALF_EVEN),
                threshold_pct=BIG_MOVE_PCT,
                circuit=quote.circuit,
            )
        )
    return found
