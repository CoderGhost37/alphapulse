"""The daily calls on Today, as pure functions. Change the rule only here.

Today v2, from 25 Dec 2026. Each morning every stock he holds, and every stock that could be
bought, is read at the latest close: its rank on today's Trend 20 board (12- and 6-month
return, each for its risk, among the 200 most traded), and its price trend against its 50- and
200-day averages. A stock is bought at rank `BUY_RANK` or better in an uptrend and
held until its rank falls past `HOLD_RANK`, it leaves the pool, or its trend turns down. The
wide gap between the two ranks lets a winner run. Every stock takes one slot of the book; a
winner is never trimmed. No new stock is bought while the Nifty 500 closes under its 200-day
average.

The backtest in `docs/TODAY-V2.md` ran from June 2006 to November 2026 on Trend 20's cleaned
pool, with Groww's charges, 0.2% slippage a side and today's capital gains tax. This rule beat
the rule it replaced after tax in each half, each third and each ten-year window of that
history. One path, survivors only, no dividends: the edge is not proven. Fund ownership cannot
be tested, so it is shown as context only.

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
from alphapulse.trendcalm.rule import Close, OwnLot, Wait, long_term, long_term_from, own_view

# Days built before v2 were read with rule 1 and keep their calls.
RULE_VERSION = 2

SLOTS = 12
# Bought at this momentum rank or better, in an uptrend.
BUY_RANK = 15
# Held until the rank falls past this, the stock leaves the pool, or its trend turns down.
HOLD_RANK = 60
SECTOR_CAP = 3
BUY_LIMIT_PCT = Decimal(1)
# The share of the pool above its 50-day average under which a rising market is narrow.
BREADTH_PCT = Decimal(50)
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


# ---------------------------------------------------------------- the market


class Regime(StrEnum):
    # The Nifty 500 is over its 200-day average and most of the pool over its 50-day.
    GREEN = "green"
    # The Nifty 500 is over its 200-day average, but under `BREADTH_PCT` of the pool is over
    # its 50-day: a narrow market. Buys go on.
    AMBER = "amber"
    # The Nifty 500 is under its 200-day average: no new stock is bought.
    RED = "red"
    # The Nifty 500's close of the session or its average is not stored: no buy is made.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Market:
    nifty500: Decimal | None
    nifty500_ema200: Decimal | None
    # The share of the pool whose close is over its 50-day average, percent.
    breadth: Decimal | None
    # India VIX's latest close and its day, context only: no backtest tested it.
    vix: Decimal | None = None
    vix_day: date | None = None


def regime(market: Market | None) -> Regime:
    if market is None or market.nifty500 is None or market.nifty500_ema200 is None:
        return Regime.UNKNOWN
    if market.nifty500 < market.nifty500_ema200:
        return Regime.RED
    if market.breadth is not None and market.breadth < BREADTH_PCT:
        return Regime.AMBER
    return Regime.GREEN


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
    # The 14-day average true range at the latest close, context only.
    atr: Decimal | None = None


# ---------------------------------------------------------------- calls


@dataclass(frozen=True)
class Facts:
    """What a call rests on. The fund ranks never change a call."""

    rank: int | None
    close: Decimal
    ema50: Decimal
    ema200: Decimal
    from_high: Decimal | None
    fund_rank: int | None
    conviction_rank: int | None
    trend: int
    atr: Decimal | None = None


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
    # Only in days built before v2, which paced the sales.
    PACED = "paced"
    # Every share that could go now is a young winner that waits until it is long-term.
    LONG_TERM = "long_term"


class BuyLater(StrEnum):
    # The sector already has `SECTOR_CAP` stocks held or bought.
    SECTOR_CAP = "sector_cap"
    # The whole shares a slot buys come to under half a slot: one share costs more than a slot,
    # or two cost more than a slot with charges and one is under half of it.
    ABOVE_SLOT = "above_slot"
    # Every slot is taken by a stock he keeps.
    BOOK_FULL = "book_full"
    # The Nifty 500 closed under its 200-day average.
    MARKET_DOWN = "market_down"
    # The Nifty 500's close of the session is not stored.
    NO_MARKET = "no_market"
    # Only in days built before v2, which paced buys and paid them from freed money.
    PACED = "paced"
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
    # Today's shares sold short-term, a purchase day at a time, with when each turns long-term.
    short: tuple[Wait, ...] = ()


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
    """Only in days built before v2: v2 never trims a winner."""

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
    # His shares already, above 0 when an earlier buy filled only in part or he holds under
    # half a slot, and this buys the rest.
    held: Decimal
    facts: Facts
    # Today's limit, whether or not the buy is placed.
    limit: Decimal
    order: LimitOrder | BuyLater
    # The money the buy aims at: a slot less what he holds of it at the close. None in days
    # built before v2.
    target: Decimal | None = None
    verb: Literal["buy"] = "buy"


@dataclass(frozen=True)
class Hold:
    stock: Stock
    held: Decimal
    facts: Facts
    # His shares still short-term, a purchase day at a time, with when each turns long-term.
    # Empty when every share is long-term, None when his lots are not known.
    short: tuple[Wait, ...] | None = None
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
    # The money freed by earlier sales, an estimate. Context only since v2: the buys are sized
    # by the slot, and he decides the money.
    freed_cash: Decimal
    slot: Decimal
    # Sales, then buys, then holds and no calls, each in the order the rule took them.
    calls: tuple[Call, ...]
    market: Market | None = None
    # The stocks he keeps after today's sales, each taking a slot. None before v2.
    kept: int | None = None
    rule_version: int = 1


# ---------------------------------------------------------------- the rule


def trend(close: Decimal, ema50: Decimal, ema200: Decimal) -> int:
    if close > ema200 and ema50 > ema200:
        return 1
    if close < ema200 and ema50 < ema200:
        return -1
    return 0


def could_buy(rank: int | None) -> bool:
    """Whether a stock at this rank is bought in an uptrend: the only ranks worth reading."""
    return rank is not None and rank <= BUY_RANK


def exits(facts: Facts) -> bool:
    """Whether a held stock is sold: past `HOLD_RANK` or outside the pool, or in a downtrend."""
    return facts.rank is None or facts.rank > HOLD_RANK or facts.trend < 0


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
    facts = Facts(
        found.rank,
        close.price,
        ema50,
        ema200,
        found.from_high,
        found.fund_rank,
        found.conviction_rank,
        trend(close.price, ema50, ema200),
        found.atr,
    )
    return close, facts


def _short(lots: Sequence[OwnLot], shares: Decimal, today: date) -> tuple[Wait, ...]:
    """Of the oldest `shares` of `lots`, those still short-term today, one entry a purchase day."""
    days: dict[date, Decimal] = {}
    left = shares
    for lot in sorted(lots, key=lambda x: x.bought):
        if left <= 0:
            break
        taken = min(left, lot.quantity)
        left -= taken
        if not long_term(lot.bought, today):
            days[lot.bought] = days.get(lot.bought, ZERO) + taken
    return tuple(Wait(q, d, long_term_from(d)) for d, q in sorted(days.items()))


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
    return Tax(short, long, tuple(waits), behind, _short(lots, Decimal(shares), today))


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


def _sales(wanted: Sequence[_Scored], today: date) -> list[Sell]:
    """Each sale sells every share his lots let go today: worst rank first, then the largest."""
    done: list[Sell] = []
    ordered = sorted(
        wanted,
        key=lambda x: (-(x.facts.rank or HOLD_RANK * 100), -x.value, x.found.stock.isin),
    )
    for scored in ordered:
        found, close = scored.found, scored.close
        shares = int(found.held)
        sellable = _sellable(found.lots, close, today)
        if sellable is not None:
            shares = int(min(Decimal(shares), sellable))
        order: MarketOrder | SaleLater
        order = SaleLater.LONG_TERM if shares <= 0 else MarketOrder(shares, shares * close.price)
        sold = shares if isinstance(order, MarketOrder) else 0
        tax = _tax(found.lots, close, found.held, sold, today)
        done.append(Sell(found.stock, found.held, scored.facts, order, tax))
    return done


def _buys(
    candidates: Sequence[_Scored],
    sectors: Counter[str],
    slot: Decimal,
    free: int,
    market: Regime,
) -> list[Buy]:
    """Every buy in rank order, each up to a slot less what he holds, sized at its limit with
    charges. No money limits a buy: he decides what to put in. A new stock takes one of the
    `free` slots and a place in its sector; a top-up takes neither.
    """
    done: list[Buy] = []
    ordered = sorted(candidates, key=lambda x: (x.facts.rank or 0, x.found.stock.isin))
    for scored in ordered:
        found = scored.found
        sector = found.stock.sector
        new = found.held <= 0
        limit = limit_price(scored.close.price, found.month_close)
        wanted = slot_shares(slot, found.held, scored.close.price, limit)
        order: LimitOrder | BuyLater
        if market is Regime.UNKNOWN:
            order = BuyLater.NO_MARKET
        elif market is Regime.RED:
            order = BuyLater.MARKET_DOWN
        elif wanted < 1 or (new and wanted * limit < slot / 2):
            order = BuyLater.ABOVE_SLOT
        elif new and sector is not None and sectors[sector] >= SECTOR_CAP:
            order = BuyLater.SECTOR_CAP
        elif new and free <= 0:
            order = BuyLater.BOOK_FULL
        else:
            order = LimitOrder(wanted, limit, wanted * limit)
            if new:
                free -= 1
                # Only a buy placed today takes a place in its sector.
                if sector is not None:
                    sectors[sector] += 1
        target = max(ZERO, slot - found.held * scored.close.price)
        done.append(Buy(found.stock, found.held, scored.facts, limit, order, target))
    return done


def day(
    trade_date: date,
    prices_session: date,
    inputs: Iterable[Input],
    freed_cash: Decimal,
    market: Market | None,
) -> Day:
    """Today's calls from the inputs at the close of `prices_session`. A slot is his stocks
    and `freed_cash`, the money earlier sales freed, over `SLOTS`.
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

    wanted: list[_Scored] = []
    holds: list[Hold] = []
    candidates: list[_Scored] = []
    for s in scored:
        found = s.found
        limit = limit_price(s.close.price, found.month_close)
        buyable = could_buy(s.facts.rank) and s.facts.trend > 0
        if found.held <= 0:
            if buyable:
                candidates.append(s)
        elif exits(s.facts):
            wanted.append(s)
        elif (
            buyable
            and s.value < slot / 2
            and slot_shares(slot, found.held, s.close.price, limit) > 0
        ):
            candidates.append(s)
        else:
            lots = found.lots
            short = None if lots is None else _short(lots, found.held, trade_date)
            holds.append(Hold(found.stock, found.held, s.facts, short))

    sales = _sales(wanted, trade_date)
    # A sale that waits, or sells only part today, still holds its slot and its sector.
    gone = {
        x.stock.isin for x in sales if isinstance(x.order, MarketOrder) and x.order.shares >= x.held
    }
    kept = [s.found.stock for s in scored if s.found.held > 0] + [x.stock for x in missing]
    kept = [x for x in kept if x.isin not in gone]
    sectors = Counter(x.sector for x in kept if x.sector is not None)
    buys = _buys(candidates, sectors, slot, SLOTS - len(kept), regime(market))
    return Day(
        trade_date,
        prices_session,
        stock_value,
        freed_cash,
        slot,
        (*sales, *buys, *holds, *missing),
        market,
        len(kept),
        RULE_VERSION,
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
