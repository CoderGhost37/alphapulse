"""The fund picks rule, whole: which 25 stocks, what share of his money each gets, and what to do
with each stock he holds. Pure: no database, no clock, no I/O, so every reader of the rule
(the two screens and the monthly Telegram digest) derives it from the same code.

The list is the top `LIST_SIZE` Indian stocks by total weight across India's diversified equity
funds. Each gets its share of the list's total weight, capped at `MAX_WEIGHT_PCT`. Against his
Groww holdings, a pick he lacks is a buy, a held pick is topped up or trimmed when it is
`BAND_PCT` or more away from its share, a holding that falls off the list is kept until it ranks
below `EXIT_RANK`, then sold. The change counts (funds that added, increased, reduced or removed)
are reasons shown beside an action and never change one.
"""

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_FLOOR, Decimal
from enum import StrEnum

LIST_SIZE = 25
# Ranks 26 to EXIT_RANK are kept, so a stock hovering at the list's edge does not make him trade
# and pay tax every month.
EXIT_RANK = 35
# SEBI's limit for one stock in a mutual fund scheme.
MAX_WEIGHT_PCT = Decimal(10)
BAND_PCT = Decimal(1)
# A month covering fewer of AMFI's diversified schemes than this drives nothing.
MIN_COVERAGE_PCT = 90

METHOD: tuple[str, ...] = (
    f"The list is the {LIST_SIZE} Indian stocks that India's diversified equity funds hold the "
    "most, counted by adding up each fund's percentage in the stock. Each stock's share of your "
    f"money is its share of that total, with no stock above {MAX_WEIGHT_PCT}%, the same limit "
    "SEBI sets for one stock in a mutual fund.",
    "Buy the picks you do not own, top up or trim a pick that is more than "
    f"{BAND_PCT}% of your stock money away from its share, and sell a stock only after it falls "
    f"below rank {EXIT_RANK}, so a stock at the edge of the list does not make you trade every "
    "month.",
    "Money you say is waiting in Groww is counted with your stocks when the plan is built.",
    "Every order is at the market, about the last close, as soon as the month's list is out, "
    "and share counts use that close. The low and high of the month the funds disclosed are "
    "shown as context, never as a limit, because on ten years of daily prices waiting for a "
    "price at or under that high has not helped, and skipping the stocks that never came back "
    "cost more.",
)

HUNDREDTH = Decimal("0.01")


@dataclass(frozen=True)
class Month:
    month: date
    previous_month: date | None
    schemes_read: int
    schemes_expected: int
    schemes_compared: int
    imported_at: datetime
    file_sha256: str

    @property
    def usable(self) -> bool:
        return self.schemes_read * 100 >= self.schemes_expected * MIN_COVERAGE_PCT


@dataclass(frozen=True)
class Changes:
    """How many funds changed their holding against the previous month."""

    added: int
    increased: int
    reduced: int
    removed: int

    @property
    def net_buyers(self) -> int:
        return self.added + self.increased - self.reduced - self.removed


@dataclass(frozen=True)
class Stock:
    """One month's figures for a stock, with what the app knows about its ISIN."""

    isin: str
    name: str
    industry: str
    foreign: bool
    total_weight_pct: Decimal
    schemes: int
    amcs: int
    value_crore: Decimal
    share_pct: Decimal
    changes: Changes
    previous_total_weight_pct: Decimal | None
    previous_schemes: int | None
    # None when the ISIN is not in `instrument`.
    instrument_id: int | None
    symbol: str | None


@dataclass(frozen=True)
class Ranked:
    stock: Stock
    # 1 is the most held.
    rank: int
    # None with no comparison month, or when no fund held it then.
    previous_rank: int | None


@dataclass(frozen=True)
class Pick:
    ranked: Ranked
    # The list's weights sum to exactly 100.00.
    target_weight_pct: Decimal
    uncapped_weight_pct: Decimal


@dataclass(frozen=True)
class Consensus:
    month: Month
    # Every Indian stock a fund holds, in rank order.
    ranked: tuple[Ranked, ...]
    # The first LIST_SIZE of `ranked`, weighted.
    picks: tuple[Pick, ...]

    def standing(self, isin: str) -> Ranked | None:
        return next((r for r in self.ranked if r.stock.isin == isin), None)

    def entered(self) -> tuple[Ranked, ...]:
        if self.month.previous_month is None:
            return ()
        return tuple(
            p.ranked
            for p in self.picks
            if p.ranked.previous_rank is None or p.ranked.previous_rank > LIST_SIZE
        )

    def left(self) -> tuple[Ranked, ...]:
        return tuple(
            r
            for r in self.ranked[LIST_SIZE:]
            if r.previous_rank is not None and r.previous_rank <= LIST_SIZE
        )

    def most_bought(self, count: int = 10) -> tuple[Ranked, ...]:
        found = [r for r in self.ranked if r.stock.changes.net_buyers > 0]
        found.sort(key=lambda r: (-r.stock.changes.net_buyers, r.rank))
        return tuple(found[:count])

    def most_sold(self, count: int = 10) -> tuple[Ranked, ...]:
        found = [r for r in self.ranked if r.stock.changes.net_buyers < 0]
        found.sort(key=lambda r: (r.stock.changes.net_buyers, r.rank))
        return tuple(found[:count])


def _rank_order(stocks: Iterable[Stock], weight: Callable[[Stock], Decimal]) -> list[Stock]:
    return sorted(stocks, key=lambda s: (-weight(s), s.isin))


def _capped(totals: Sequence[Decimal]) -> list[Decimal]:
    """Each total's share of 100, none above the cap: a share over it is fixed at the cap and
    the rest is shared again among the others in proportion, until none is over.
    """
    if len(totals) * MAX_WEIGHT_PCT < 100:
        raise ValueError(f"{len(totals)} stocks cannot share 100% at {MAX_WEIGHT_PCT}% each")
    capped: set[int] = set()
    while True:
        free_total = sum((t for i, t in enumerate(totals) if i not in capped), Decimal(0))
        room = 100 - MAX_WEIGHT_PCT * len(capped)
        shares = [
            MAX_WEIGHT_PCT if i in capped else t * room / free_total for i, t in enumerate(totals)
        ]
        over = {i for i, share in enumerate(shares) if i not in capped and share > MAX_WEIGHT_PCT}
        if not over:
            return shares
        capped |= over


def _to_hundredths(shares: Sequence[Decimal]) -> list[Decimal]:
    """Rounded to 0.01 by largest remainder, so they still sum to exactly 100.00."""
    floors = [s.quantize(HUNDREDTH, rounding=ROUND_FLOOR) for s in shares]
    left = int((100 - sum(floors, Decimal(0))) / HUNDREDTH)
    by_remainder = sorted(range(len(shares)), key=lambda i: (-(shares[i] - floors[i]), i))
    for i in by_remainder[:left]:
        floors[i] += HUNDREDTH
    return floors


def consensus(month: Month, stocks: Iterable[Stock]) -> Consensus:
    rows = [s for s in stocks if not s.foreign]
    current = _rank_order((s for s in rows if s.schemes > 0), lambda s: s.total_weight_pct)
    before = _rank_order(
        (s for s in rows if s.previous_schemes),
        lambda s: s.previous_total_weight_pct or Decimal(0),
    )
    previous_rank = {s.isin: i for i, s in enumerate(before, 1)}
    ranked = tuple(Ranked(s, i, previous_rank.get(s.isin)) for i, s in enumerate(current, 1))
    listed = ranked[:LIST_SIZE]
    totals = [r.stock.total_weight_pct for r in listed]
    whole = sum(totals, Decimal(0))
    targets = _to_hundredths(_capped(totals))
    picks = tuple(
        Pick(r, target, (r.stock.total_weight_pct * 100 / whole).quantize(HUNDREDTH))
        for r, target in zip(listed, targets, strict=True)
    )
    return Consensus(month, ranked, picks)


@dataclass(frozen=True)
class Close:
    day: date
    price: Decimal


@dataclass(frozen=True)
class Held:
    """One stock in his latest Groww holdings."""

    isin: str
    name: str
    symbol: str | None
    instrument_id: int
    quantity: Decimal
    average_price: Decimal | None
    close: Close | None

    @property
    def value(self) -> Decimal | None:
        return None if self.close is None else self.quantity * self.close.price


@dataclass(frozen=True)
class Shares:
    """A whole number of shares at the last close."""

    count: int
    close: Close

    def __post_init__(self) -> None:
        if self.count < 1:
            raise ValueError("an order is at least one share")

    @property
    def amount(self) -> Decimal:
        return self.count * self.close.price


@dataclass(frozen=True)
class BelowOneShare:
    """The target is smaller than one share's price."""

    close: Close


@dataclass(frozen=True)
class NoPrice:
    """No daily close is on file."""


@dataclass(frozen=True)
class NoBudget:
    """No priced stock holding, so there is no money to split."""


# How a buy is sized. Exactly one applies.
Sizing = Shares | BelowOneShare | NoPrice | NoBudget


class HoldWhy(StrEnum):
    WITHIN_BAND = "within_band"
    UNDER_ONE_SHARE = "under_one_share"
    NO_PRICE = "no_price"


@dataclass(frozen=True)
class Buy:
    pick: Pick
    # None with NoBudget.
    target_value: Decimal | None
    sizing: Sizing


@dataclass(frozen=True)
class Add:
    pick: Pick
    held: Held
    shares: Shares
    current_weight_pct: Decimal


@dataclass(frozen=True)
class Trim:
    pick: Pick
    held: Held
    shares: Shares
    current_weight_pct: Decimal


@dataclass(frozen=True)
class Hold:
    pick: Pick
    held: Held
    why: HoldWhy
    # None exactly when why is NO_PRICE.
    current_weight_pct: Decimal | None


@dataclass(frozen=True)
class Keep:
    """Held and off the list, but not below EXIT_RANK yet."""

    standing: Ranked
    held: Held


@dataclass(frozen=True)
class Sell:
    """Every share held. `standing` is None when no fund holds it."""

    standing: Ranked | None
    held: Held
    # Of his priced stock value, kept stocks included. None with no close.
    current_weight_pct: Decimal | None


Action = Buy | Add | Trim | Hold | Keep | Sell


@dataclass(frozen=True)
class Budget:
    # His priced stock holdings at the last close.
    stock_value: Decimal
    kept_value: Decimal
    # Money he says is waiting in Groww. Groww's cash cannot be read, so it is 0 unless he
    # states it.
    cash: Decimal
    # Stock holdings left out of stock_value for want of a close.
    unpriced: tuple[Held, ...]

    @property
    def budget(self) -> Decimal:
        """What the list's weights are shares of. Kept holdings stay outside it, so the buys
        are paid for by the sells, the trims and the cash.
        """
        return self.stock_value - self.kept_value + self.cash


@dataclass(frozen=True)
class Advice:
    budget: Budget
    # Sell, Trim, Buy, Add, Hold, Keep; largest amount first within each.
    actions: tuple[Action, ...]


ORDER: Mapping[type, int] = {Sell: 0, Trim: 1, Buy: 2, Add: 3, Hold: 4, Keep: 5}


def _amount(action: Action) -> Decimal:
    match action:
        case Add(shares=shares) | Trim(shares=shares):
            return shares.amount
        case Buy(target_value=value):
            return value or Decimal(0)
        case Hold(held=held) | Keep(held=held) | Sell(held=held):
            return held.value or Decimal(0)


def _buy(pick: Pick, budget: Decimal, close: Close | None) -> Buy:
    if budget <= 0:
        return Buy(pick, None, NoBudget())
    target = pick.target_weight_pct * budget / 100
    if close is None:
        return Buy(pick, target, NoPrice())
    count = math.floor(target / close.price)
    return Buy(pick, target, Shares(count, close) if count else BelowOneShare(close))


def _held_pick(pick: Pick, held: Held, budget: Decimal) -> Add | Trim | Hold:
    value = held.value
    if held.close is None or value is None:
        return Hold(pick, held, HoldWhy.NO_PRICE, None)
    current = value * 100 / budget
    shown = current.quantize(HUNDREDTH)
    gap = pick.target_weight_pct - current
    # From rupees, not from `gap`: a percentage round trip turns an exact share into 0.99.
    count = math.floor(abs(pick.target_weight_pct * budget / 100 - value) / held.close.price)
    if abs(gap) < BAND_PCT:
        return Hold(pick, held, HoldWhy.WITHIN_BAND, shown)
    if count == 0:
        return Hold(pick, held, HoldWhy.UNDER_ONE_SHARE, shown)
    shares = Shares(count, held.close)
    return Add(pick, held, shares, shown) if gap > 0 else Trim(pick, held, shares, shown)


def advise(
    consensus: Consensus,
    held: Sequence[Held],
    closes: Mapping[int, Close],
    cash: Decimal = Decimal(0),
) -> Advice:
    """One action for every pick and every holding. `closes` is the latest daily close by
    instrument id, for pricing picks he does not hold. `cash` is money he says is waiting in
    Groww, counted in the budget with his stocks.
    """
    if cash < 0:
        raise ValueError(f"cash waiting in Groww cannot be negative: {cash}")
    by_isin = {h.isin: h for h in held}
    listed = {p.ranked.stock.isin for p in consensus.picks}
    stock_value = sum((h.value for h in held if h.value is not None), Decimal(0))
    off_list: list[Keep | Sell] = []
    for h in held:
        if h.isin in listed:
            continue
        standing = consensus.standing(h.isin)
        if standing is not None and standing.rank <= EXIT_RANK:
            off_list.append(Keep(standing, h))
            continue
        value = h.value
        weight = (
            None
            if value is None or not stock_value
            else (value * 100 / stock_value).quantize(HUNDREDTH)
        )
        off_list.append(Sell(standing, h, weight))
    kept_value = sum(
        (a.held.value for a in off_list if isinstance(a, Keep) and a.held.value is not None),
        Decimal(0),
    )
    budget = Budget(stock_value, kept_value, cash, tuple(h for h in held if h.value is None))
    actions: list[Action] = list(off_list)
    for pick in consensus.picks:
        holding = by_isin.get(pick.ranked.stock.isin)
        if holding is None:
            instrument_id = pick.ranked.stock.instrument_id
            close = None if instrument_id is None else closes.get(instrument_id)
            actions.append(_buy(pick, budget.budget, close))
        else:
            actions.append(_held_pick(pick, holding, budget.budget))
    actions.sort(key=lambda a: (ORDER[type(a)], -_amount(a)))
    return Advice(budget, tuple(actions))
