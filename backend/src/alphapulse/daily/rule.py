"""The daily calls on Today, as pure functions. Change the rule only here.

Each morning every stock he holds, and every stock that could be bought, gets a score from two
readings at the latest close: its momentum rank on today's Trend 20 board, and its price trend
against its 50- and 200-day averages. A stock is bought at `ENTER` and sold at `EXIT`, so a
call made today needs both readings to turn before it flips. The calls are paced: a few
orders a day, sales first, buys only from the money earlier sales freed.

GPT-6.3 Astra's backtest from 1 Jun 2006 to 23 Nov 2026, on Trend 20's cleaned pool and costs,
made 21.46% a year with a worst fall of 63.1% and 36 trades a year, against 20.05%, 75.0% and
33 for Trend 20 as built. One path, survivors only, no dividends: not proven. Fund ownership
has nine months of history and cannot be tested, so it only breaks a tie between buys.

`daily.store` reads the inputs and stores the day.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from alphapulse.picks.charges import Side, charges
from alphapulse.trendcalm.rule import Close, OwnLot, Wait, long_term, own_view

# Momentum points by today's Trend 20 rank: up to 20th, 21st to 50th, 51st to 100th. A worse
# rank, or a stock outside the pool, scores OUTSIDE.
MOMENTUM_BANDS = ((20, 2), (50, 1), (100, 0))
OUTSIDE = -1
MOMENTUM_WEIGHT = Decimal("0.5")
TREND_WEIGHT = Decimal("0.5")
ENTER = Decimal("1.2")
EXIT = Decimal("-0.5")

SLOTS = 20
# A holding worth more than `TRIM_SLOTS` slots is trimmed to `MOST_SLOTS`, so a trim sells at
# least half a slot.
MOST_SLOTS = 2
TRIM_SLOTS = Decimal("2.5")
# One sale order sells at most this many slots' worth; the rest is sold on later sessions.
ORDER_SLOTS = 2
SECTOR_CAP = 5
# Pacing for usability, and because the rule is unproven: not a tested optimum.
MOST_SALES = 3
MOST_BUYS = 2
BUY_LIMIT_PCT = Decimal(1)
# NSE's tick by price band since 15 Apr 2025: each band's upper end, exclusive, and its tick.
# A stock's band for a month is set by its last close of the month before.
TICKS = (
    (Decimal(250), Decimal("0.01")),
    (Decimal(1_000), Decimal("0.05")),
    (Decimal(5_000), Decimal("0.10")),
    (Decimal(10_000), Decimal("0.50")),
    (Decimal(20_000), Decimal("1.00")),
    (None, Decimal("5.00")),
)

HUNDRED = Decimal(100)
ZERO = Decimal(0)


# ---------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Stock:
    isin: str
    instrument_id: int
    symbol: str
    name: str
    sector: str | None


@dataclass(frozen=True)
class Input:
    """One stock as `daily.store` read it at the latest close."""

    stock: Stock
    # His shares at Groww's sync, 0 when not held.
    held: Decimal
    # Its latest stored close, which may be older than the session.
    close: Close | None
    ema50: Decimal | None
    ema200: Decimal | None
    # The close against the 52-week high, in percent.
    from_high: Decimal | None
    # Today's rank on the Trend 20 board, None outside the pool.
    rank: int | None
    fund_rank: int | None
    conviction_rank: int | None
    # Its last close of the month before the trade date's, which sets its tick for the month.
    month_close: Decimal | None
    # A split, bonus or demerger is pending or too recent to trust the price or the count.
    corporate_action: bool
    # False when the Trend 20 board could not rank the stock for its history, whether it is in
    # the board's universe or held outside it: under a year of sessions, a one-day move past
    # the board's limits, or a corporate action in the last year. Such a stock is not outside
    # the pool, it is unranked. A price too low to rank is not history: that stock is outside.
    eligible: bool
    # His open lots, oldest first, when his imported trades account for Groww's count.
    lots: tuple[OwnLot, ...] | None


# ---------------------------------------------------------------- calls


@dataclass(frozen=True)
class Facts:
    """What a call rests on. The fund ranks never change a call; they break a tie between buys."""

    rank: int | None
    close: Decimal
    ema50: Decimal
    ema200: Decimal
    from_high: Decimal | None
    fund_rank: int | None
    conviction_rank: int | None
    momentum: int
    trend: int
    score: Decimal


@dataclass(frozen=True)
class MarketOrder:
    shares: int
    # At the last close: what the order brings in, roughly.
    amount: Decimal


@dataclass(frozen=True)
class LimitOrder:
    shares: int
    limit: Decimal
    # At the limit: the most the order costs, before charges.
    amount: Decimal


class SaleLater(StrEnum):
    # Today's sales are already at `MOST_SALES`.
    PACED = "paced"
    # Every share that could go now is a young winner that waits until it is long-term.
    LONG_TERM = "long_term"


class BuyLater(StrEnum):
    # The sector already has `SECTOR_CAP` stocks held or bought.
    SECTOR_CAP = "sector_cap"
    # The whole shares a slot buys come to under half a slot: one share costs more than a slot,
    # or two cost more than a slot with charges and one is under half of it.
    ABOVE_SLOT = "above_slot"
    # Today's buys are already at `MOST_BUYS`.
    PACED = "paced"
    # The money freed by sales has run out.
    NO_CASH = "no_cash"


@dataclass(frozen=True)
class Tax:
    """The shares a sale sells today, oldest first as a demat sells them, from his own lots."""

    short_gain: Decimal
    long_gain: Decimal
    # Young winners that wait until they turn long-term.
    waits: tuple[Wait, ...]
    # Shares bought after a lot that waits, so they cannot be sold before it.
    behind: Decimal


@dataclass(frozen=True)
class Sell:
    stock: Stock
    held: Decimal
    facts: Facts
    order: MarketOrder | SaleLater
    # None when his imported trades do not account for Groww's count.
    tax: Tax | None
    verb: Literal["sell"] = "sell"


@dataclass(frozen=True)
class Trim:
    stock: Stock
    held: Decimal
    facts: Facts
    # The shares it is trimmed to.
    keep: int
    order: MarketOrder | SaleLater
    tax: Tax | None
    verb: Literal["trim"] = "trim"


@dataclass(frozen=True)
class Buy:
    stock: Stock
    # His shares already, above 0 when an earlier buy filled only in part and this buys the rest.
    held: Decimal
    facts: Facts
    # Today's limit, whether or not the buy is placed.
    limit: Decimal
    order: LimitOrder | BuyLater
    verb: Literal["buy"] = "buy"


@dataclass(frozen=True)
class Hold:
    stock: Stock
    held: Decimal
    facts: Facts
    verb: Literal["hold"] = "hold"


class NoCallWhy(StrEnum):
    CORPORATE_ACTION = "corporate_action"
    NO_CLOSE = "no_close"
    # Under 200 sessions of prices, so no 200-day average.
    SHORT_HISTORY = "short_history"
    # Too little clean history for the Trend 20 board to rank it.
    UNRANKED = "unranked"


@dataclass(frozen=True)
class NoCall:
    stock: Stock
    held: Decimal
    # Its latest close, which may be older than the session.
    close: Close | None
    why: NoCallWhy
    verb: Literal["no_call"] = "no_call"


def value(call: NoCall, session: date) -> Decimal | None:
    """Its shares at the session's close. None without a close of that session, or after a
    split, bonus or demerger, when the close and the count may be on different bases.
    """
    close = call.close
    if call.why is NoCallWhy.CORPORATE_ACTION or close is None or close.day != session:
        return None
    return call.held * close.price


Call = Annotated[Buy | Sell | Trim | Hold | NoCall, Field(discriminator="verb")]
Sale = Sell | Trim


@dataclass(frozen=True)
class Day:
    trade_date: date
    prices_session: date
    # His stocks with a close of the session, at that close.
    stock_value: Decimal
    # The money freed by earlier sales, an estimate: the buys' budget.
    freed_cash: Decimal
    slot: Decimal
    # Sales, then buys, then holds and no calls, each in the order the rule took them.
    calls: tuple[Call, ...]


# ---------------------------------------------------------------- the rule


def momentum(rank: int | None) -> int:
    for last, points in MOMENTUM_BANDS:
        if rank is not None and rank <= last:
            return points
    return OUTSIDE


def trend(close: Decimal, ema50: Decimal, ema200: Decimal) -> int:
    if close > ema200 and ema50 > ema200:
        return 1
    if close < ema200 and ema50 < ema200:
        return -1
    return 0


def score(momentum_points: int, trend_points: int) -> Decimal:
    return MOMENTUM_WEIGHT * momentum_points + TREND_WEIGHT * trend_points


def could_buy(rank: int | None) -> bool:
    """Whether a stock at this rank reaches `ENTER` in an uptrend: the only ranks worth reading."""
    return score(momentum(rank), 1) >= ENTER


def tick(price: Decimal) -> Decimal:
    return next(size for upper, size in TICKS if upper is None or price < upper)


def limit_price(close: Decimal, month_close: Decimal | None) -> Decimal:
    """`BUY_LIMIT_PCT` over the close, down to the tick of the band last month's close puts the
    stock in, or without that close, the band of the limit itself.
    """
    raised = close * (HUNDRED + BUY_LIMIT_PCT) / HUNDRED
    size = tick(raised if month_close is None else month_close)
    return (raised / size).to_integral_value(ROUND_FLOOR) * size


def _shares(amount: Decimal, price: Decimal) -> int:
    return int((amount / price).to_integral_value(ROUND_FLOOR))


def _cost(shares: int, limit: Decimal) -> Decimal:
    amount = shares * limit
    return amount + charges(Side.BUY, amount).total


def _fit(money: Decimal, limit: Decimal) -> int:
    """The most whole shares whose cost at `limit`, charges included, fits in `money`."""
    shares = max(0, _shares(money, limit))
    while shares > 0 and _cost(shares, limit) > money:
        shares -= 1
    return shares


def slot_shares(slot: Decimal, held: Decimal, close: Decimal, limit: Decimal) -> int:
    """The most whole shares a buy at `limit` takes, charges included, to fill a slot less
    what he holds of the stock at `close`.
    """
    return _fit(slot - held * close, limit)


def _facts(found: Input, session: date) -> tuple[Close, Facts] | NoCallWhy:
    """The facts a call rests on, or why there can be no call."""
    close, ema50, ema200 = found.close, found.ema50, found.ema200
    if found.corporate_action:
        return NoCallWhy.CORPORATE_ACTION
    if close is None or close.day != session:
        return NoCallWhy.NO_CLOSE
    if ema50 is None or ema200 is None:
        return NoCallWhy.SHORT_HISTORY
    if not found.eligible:
        return NoCallWhy.UNRANKED
    m = momentum(found.rank)
    t = trend(close.price, ema50, ema200)
    facts = Facts(
        found.rank,
        close.price,
        ema50,
        ema200,
        found.from_high,
        found.fund_rank,
        found.conviction_rank,
        m,
        t,
        score(m, t),
    )
    return close, facts


def _tax(
    lots: Sequence[OwnLot] | None, close: Close, selling: Decimal, shares: int, today: date
) -> Tax | None:
    """The gain or loss of selling `shares` today, oldest first, and which of the `selling`
    shares the sale wants must wait. `own_view` reads all his lots, so a day's lots stay
    together: the order of two buys on one day is not known. The shares that cannot go today
    are taken a purchase day at a time, oldest first, from the first day that waits: each
    day's young winners wait until their date, its other shares wait behind them, until the
    sale's shares are covered.
    """
    if lots is None:
        return None
    own = own_view(lots, close, today)
    if own is None:
        return None
    left = Decimal(shares)
    short = long = ZERO
    for lot in sorted(lots, key=lambda x: x.bought):
        if left <= 0:
            break
        taken = min(left, lot.quantity)
        gain = (close.price - lot.price) * taken
        if long_term(lot.bought, today):
            long += gain
        else:
            short += gain
        left -= taken
    held_back = max(ZERO, selling - own.sell_now)
    young = {w.bought: w for w in own.waits}
    days: dict[date, Decimal] = {}
    for lot in lots:
        days[lot.bought] = days.get(lot.bought, ZERO) + lot.quantity
    waits: list[Wait] = []
    behind = ZERO
    for day in sorted(d for d in days if own.waits and d >= own.waits[0].bought):
        if held_back <= 0:
            break
        winners = young[day].quantity if day in young else ZERO
        if winners > 0:
            waits.append(replace(young[day], quantity=min(held_back, winners)))
            held_back -= waits[-1].quantity
        others = min(held_back, days[day] - winners)
        behind += others
        held_back -= others
    return Tax(short, long, tuple(waits), behind)


def _sellable(lots: Sequence[OwnLot] | None, close: Close, today: date) -> Decimal | None:
    """The shares his own lots let go today, None when the lots are not known."""
    if lots is None:
        return None
    own = own_view(lots, close, today)
    return None if own is None else own.sell_now


@dataclass(frozen=True)
class _Scored:
    found: Input
    close: Close
    facts: Facts

    @property
    def value(self) -> Decimal:
        return self.found.held * self.close.price


def _sales(wanted: Sequence[tuple[_Scored, int | None]], slot: Decimal, today: date) -> list[Sale]:
    """Sales in order, each `(scored, keep)`: keep is None to sell all, else the trim's target."""
    done: list[Sale] = []
    placed = 0
    ordered = sorted(wanted, key=lambda x: (x[0].facts.score, -x[0].value, x[0].found.stock.isin))
    for scored, keep in ordered:
        found, close = scored.found, scored.close
        selling = found.held - (keep or 0)
        # At least one share, so a share worth more than the cap is still sold.
        cap = max(1, _shares(ORDER_SLOTS * slot, close.price))
        shares = int(min(selling, Decimal(cap)))
        sellable = _sellable(found.lots, close, today)
        if sellable is not None:
            shares = int(min(Decimal(shares), sellable))
        order: MarketOrder | SaleLater
        if shares <= 0:
            order = SaleLater.LONG_TERM
        elif placed >= MOST_SALES:
            order = SaleLater.PACED
        else:
            order = MarketOrder(shares, shares * close.price)
            placed += 1
        sold = shares if isinstance(order, MarketOrder) else 0
        tax = _tax(found.lots, close, selling, sold, today)
        if keep is None:
            done.append(Sell(found.stock, found.held, scored.facts, order, tax))
        else:
            done.append(Trim(found.stock, found.held, scored.facts, keep, order, tax))
    return done


def _buys(
    candidates: Sequence[_Scored],
    sectors: Counter[str],
    slot: Decimal,
    cash: Decimal,
) -> list[Buy]:
    """Buys in order, each up to a slot less what he holds, sized at its limit with charges.
    A buy no money could make waits first: one share with charges costs more than the room in
    the slot, or for a new buy, the whole shares that fit come to under half a slot. Then a
    new buy the money left cuts under half a slot, or a buy it leaves no share, waits for
    money, as does every buy after it; a top-up buys what fits, the holding being already part
    of the slot.
    """
    done: list[Buy] = []
    placed = 0
    ran_out = False
    ordered = sorted(
        candidates,
        key=lambda x: (
            -x.facts.score,
            x.facts.fund_rank is None,
            x.facts.fund_rank or 0,
            x.facts.rank or 0,
            x.found.stock.isin,
        ),
    )
    for scored in ordered:
        found = scored.found
        sector = found.stock.sector
        new = found.held <= 0
        limit = limit_price(scored.close.price, found.month_close)
        wanted = slot_shares(slot, found.held, scored.close.price, limit)
        order: LimitOrder | BuyLater
        # With no stocks and no money freed, a slot is nothing: that is no money, not a price.
        if slot <= 0:
            order = BuyLater.NO_CASH
        elif wanted < 1 or (new and wanted * limit < slot / 2):
            order = BuyLater.ABOVE_SLOT
        elif new and sector is not None and sectors[sector] >= SECTOR_CAP:
            order = BuyLater.SECTOR_CAP
        else:
            shares = min(wanted, _fit(cash, limit))
            if placed >= MOST_BUYS:
                order = BuyLater.PACED
            elif ran_out or shares < 1 or (new and shares * limit < slot / 2):
                ran_out = True
                order = BuyLater.NO_CASH
            else:
                order = LimitOrder(shares, limit, shares * limit)
                cash -= _cost(shares, limit)
                placed += 1
                # Only a buy placed today takes a place in its sector.
                if new and sector is not None:
                    sectors[sector] += 1
        done.append(Buy(found.stock, found.held, scored.facts, limit, order))
    return done


def day(
    trade_date: date, prices_session: date, inputs: Iterable[Input], freed_cash: Decimal
) -> Day:
    """Today's calls from the inputs at the close of `prices_session`. `freed_cash` is the
    money earlier sales freed, the only money the buys spend.
    """
    scored: list[_Scored] = []
    missing: list[NoCall] = []
    for found in inputs:
        read = _facts(found, prices_session)
        if isinstance(read, NoCallWhy):
            if found.held > 0:
                missing.append(NoCall(found.stock, found.held, found.close, read))
            continue
        scored.append(_Scored(found, *read))

    stock_value = sum((s.value for s in scored), ZERO) + sum(
        (v for x in missing if (v := value(x, prices_session)) is not None), ZERO
    )
    slot = (stock_value + freed_cash) / SLOTS
    # A held stock with no usable price shrinks every slot, so no holding is trimmed that day.
    may_trim = all(value(x, prices_session) is not None for x in missing)

    wanted: list[tuple[_Scored, int | None]] = []
    holds: list[Hold] = []
    candidates: list[_Scored] = []
    for s in scored:
        found = s.found
        limit = limit_price(s.close.price, found.month_close)
        keep = max(1, _shares(MOST_SLOTS * slot, s.close.price))
        if found.held <= 0:
            if s.facts.score >= ENTER:
                candidates.append(s)
        elif s.facts.score <= EXIT:
            wanted.append((s, None))
        elif (
            s.facts.score >= ENTER
            and s.value < slot / 2
            and slot_shares(slot, found.held, s.close.price, limit) > 0
        ):
            candidates.append(s)
        elif (
            may_trim and s.value > TRIM_SLOTS * slot and s.facts.score < ENTER and found.held > keep
        ):
            wanted.append((s, keep))
        else:
            holds.append(Hold(found.stock, found.held, s.facts))

    sales = _sales(wanted, slot, trade_date)
    # A sale that waits, or sells only part today, still holds its place in the sector.
    gone = {
        x.stock.isin
        for x in sales
        if isinstance(x, Sell) and isinstance(x.order, MarketOrder) and x.order.shares >= x.held
    }
    kept = [s.found.stock for s in scored if s.found.held > 0] + [x.stock for x in missing]
    sectors = Counter(x.sector for x in kept if x.sector is not None and x.isin not in gone)
    buys = _buys(candidates, sectors, slot, freed_cash)
    return Day(
        trade_date,
        prices_session,
        stock_value,
        freed_cash,
        slot,
        (*sales, *buys, *holds, *missing),
    )


@dataclass(frozen=True)
class Count:
    """Groww's count of each holding after `session`, by instrument id, and the closes it is
    priced at, each with its own day.
    """

    session: date
    counts: Mapping[int, Decimal]
    closes: Mapping[int, Close]
    # The holdings whose count may have changed since the count before for a split, bonus or
    # demerger, not a trade.
    moved: frozenset[int] = frozenset()


def freed_cash(before: Decimal, counts: Mapping[int, Decimal], steps: Iterable[Count]) -> Decimal:
    """The money freed by sales, carried from `before` through each of Groww's counts since
    `counts`, in order: each holding's fall adds what it sold for at that session's close, less
    estimated charges, and each rise spends what it cost and its charges. A sale is credited
    only at a close of its own session. A rise with no close of its session spent an unknown
    sum, so the balance is zero after that step. A holding is left out of a step that it
    `moved` in. The balance never goes below zero after a step.
    """
    total = before
    then = counts
    for step in steps:
        unpriced = False
        for instrument_id in sorted(set(then) | set(step.counts)):
            change = then.get(instrument_id, ZERO) - step.counts.get(instrument_id, ZERO)
            close = step.closes.get(instrument_id)
            if change == 0 or instrument_id in step.moved:
                continue
            if close is None or close.day != step.session:
                unpriced = unpriced or change < 0
                continue
            amount = abs(change) * close.price
            if change < 0:
                total -= amount + charges(Side.BUY, amount).total
            else:
                total += amount - charges(Side.SELL, amount).total
        total = ZERO if unpriced else max(total, ZERO)
        then = step.counts
    return total


class CallState(StrEnum):
    OPEN = "open"
    # Some of the order's shares moved, not all: never shown as done.
    PARTLY = "partly"
    DONE = "done"


@dataclass(frozen=True)
class Progress:
    state: CallState
    # The order's shares Groww's count shows done, 0 for an order the rule did not place today.
    filled: int


UNTOLD = Progress(CallState.OPEN, 0)


def progress(call: Sale | Buy, count: Decimal) -> Progress:
    """How far Groww's `count` of the stock has moved the way today's order asked. An order
    the rule did not place today is open.
    """
    if isinstance(call, Buy):
        if not isinstance(call.order, LimitOrder):
            return UNTOLD
        moved, shares = count - call.held, call.order.shares
    else:
        if not isinstance(call.order, MarketOrder):
            return UNTOLD
        moved, shares = call.held - count, call.order.shares
    filled = int(min(max(moved, ZERO), Decimal(shares)))
    if filled >= shares:
        return Progress(CallState.DONE, shares)
    return Progress(CallState.PARTLY if filled > 0 else CallState.OPEN, filled)
