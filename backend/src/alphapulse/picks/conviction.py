"""The fund conviction rule, whole: which stocks India's fund managers kept buying, and how far
each scheme raised its allocation. Pure: no database, no clock, no I/O.

Whether a scheme added, increased, reduced, removed or held a stock is the mutual fund consensus
build's call, made on split-adjusted share counts. This rule only reads it. `method` does not
import this module and this module does not import `method`, so conviction never changes a pick
or an action.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import InitVar, dataclass
from decimal import Decimal

from alphapulse.models.enums import SchemeChangeStatus

LIST_SIZE = 25
# One fund house's schemes often share a manager and a model portfolio, so they count once.
MIN_AMCS = 3

RULE: tuple[str, ...] = (
    "A fund scheme makes a conviction buy when it held a stock the month before, bought more "
    "of its shares, and the stock's share of the scheme rose. The rise is in points: 5% to 7% "
    "is 2 points. More shares at a lower share of the scheme is new money spread thin, not "
    "conviction, so it does not count.",
    f"A stock is listed when schemes from {MIN_AMCS} or more fund houses made a conviction buy "
    f"of it. Foreign shares are left out. Stocks rank by the points added across schemes, then "
    f"by how many schemes bought, and the list is the first {LIST_SIZE}.",
    "Every equity scheme counts, sectoral and thematic ones too. The list is information: it "
    "never changes a pick or an action.",
    "Months running is how many months in a row, ending at the month shown, a scheme has made "
    'a conviction buy of the stock. It is shown and never scored. "At least" means the month '
    "before the run is not on file for that scheme: it was not compared that month, or no "
    "earlier month is stored.",
)

_OTHERS_ORDER = (
    SchemeChangeStatus.INCREASED,
    SchemeChangeStatus.ADDED,
    SchemeChangeStatus.HELD,
    SchemeChangeStatus.REDUCED,
    SchemeChangeStatus.REMOVED,
)
_BUILT_HERE = object()

# A stock in one scheme: its ISIN, the scheme's category and the scheme's name, the same in
# every month.
SchemeKey = tuple[str, str, str]


@dataclass(frozen=True)
class Stock:
    isin: str
    name: str
    industry: str
    foreign: bool


@dataclass(frozen=True)
class SchemeChange:
    """What one scheme did with one stock against the previous month."""

    isin: str
    category: str
    scheme: str
    amc: str
    diversified: bool
    status: SchemeChangeStatus
    previous_weight_pct: Decimal | None
    weight_pct: Decimal | None
    shares_change_pct: Decimal | None

    @property
    def key(self) -> SchemeKey:
        return (self.isin, self.category, self.scheme)

    @property
    def weight_change_pct(self) -> Decimal | None:
        """Points of the scheme gained, negative when lost. None unless held both months."""
        if self.previous_weight_pct is None or self.weight_pct is None:
            return None
        return self.weight_pct - self.previous_weight_pct


@dataclass(frozen=True)
class ConvictionBuy:
    """A scheme's change that `conviction_buy` judged a conviction buy. Nothing else builds one."""

    change: SchemeChange
    rise_pct: Decimal
    _by: InitVar[object]

    def __post_init__(self, _by: object) -> None:
        if _by is not _BUILT_HERE:
            raise TypeError("only conviction_buy builds a ConvictionBuy")


def conviction_buy(change: SchemeChange) -> ConvictionBuy | None:
    rise = change.weight_change_pct
    if change.status is not SchemeChangeStatus.INCREASED or rise is None or rise <= 0:
        return None
    return ConvictionBuy(change, rise, _BUILT_HERE)


# The stored change months before the shown one, newest first along the `previous_month`
# chain, each by scheme key. A scheme compared in a month that held the stock then or the month
# before has a row in it, so a scheme that bought more and has no row in the month before was
# not compared that month.
Earlier = Sequence[Mapping[SchemeKey, SchemeChange]]


@dataclass(frozen=True)
class Streak:
    """How many months in a row, ending at the shown month, a scheme made a conviction buy of a
    stock. At least 1. `may_be_longer` when the month before the first is not on file for the
    scheme, so the run could have started earlier.
    """

    months: int
    may_be_longer: bool


def streak(earlier: Iterable[SchemeChange | None]) -> Streak:
    """The streak of a conviction buy in the shown month. `earlier` is the scheme's row for the
    stock in each earlier change month, newest first, None where it has none. It ends where the
    stored months end.
    """
    months = 1
    for change in earlier:
        if change is None:
            return Streak(months, may_be_longer=True)
        if conviction_buy(change) is None:
            return Streak(months, may_be_longer=False)
        months += 1
    return Streak(months, may_be_longer=True)


@dataclass(frozen=True)
class BuyStreak:
    buy: ConvictionBuy
    streak: Streak


def _with_streak(buy: ConvictionBuy, earlier: Earlier) -> BuyStreak:
    key = buy.change.key
    return BuyStreak(buy, streak(month.get(key) for month in earlier))


@dataclass(frozen=True)
class Tally:
    """How the stock's other compared schemes moved, shown beside it and never scored."""

    # Schemes compared that held it the month before: every status but added.
    holders: int
    cut: int
    first_bought: int


@dataclass(frozen=True)
class Conviction:
    stock: Stock
    rank: int
    buys: tuple[ConvictionBuy, ...]
    tally: Tally

    @property
    def rise_pct(self) -> Decimal:
        return sum((b.rise_pct for b in self.buys), Decimal(0))

    @property
    def amcs(self) -> int:
        return len({b.change.amc for b in self.buys})

    @property
    def sectoral_buys(self) -> int:
        return sum(1 for b in self.buys if not b.change.diversified)

    @property
    def largest(self) -> ConvictionBuy:
        return self.buys[0]


def _by_rise(buys: Iterable[ConvictionBuy]) -> tuple[ConvictionBuy, ...]:
    return tuple(sorted(buys, key=lambda b: (-b.rise_pct, b.change.scheme, b.change.category)))


@dataclass(frozen=True)
class Running:
    """A listed stock with the streak of every one of its buys, in the order of its buys."""

    conviction: Conviction
    buys: tuple[BuyStreak, ...]

    @property
    def repeat_buyers(self) -> tuple[BuyStreak, ...]:
        """Buys whose scheme also made a conviction buy of the stock the month before."""
        return tuple(b for b in self.buys if b.streak.months >= 2)

    @property
    def longest(self) -> Streak | None:
        """The longest streak among the repeat buyers. None when there is none."""
        streaks = [b.streak for b in self.repeat_buyers]
        return max(streaks, key=lambda s: (s.months, s.may_be_longer), default=None)


def running(listed: Conviction, earlier: Earlier) -> Running:
    return Running(listed, tuple(_with_streak(buy, earlier) for buy in listed.buys))


def conviction_list(
    stocks: Mapping[str, Stock], changes: Iterable[SchemeChange], tallies: Mapping[str, Tally]
) -> tuple[Conviction, ...]:
    """The month's list: the first `LIST_SIZE` Indian stocks bought with conviction by schemes
    of at least `MIN_AMCS` fund houses. `changes` may be every change or only the increased
    ones. `stocks` and `tallies` cover each ISIN the changes name.
    """
    buys: dict[str, list[ConvictionBuy]] = defaultdict(list)
    for change in changes:
        buy = conviction_buy(change)
        if buy is not None:
            buys[change.isin].append(buy)
    listed = [
        (stocks[isin], _by_rise(found))
        for isin, found in buys.items()
        if not stocks[isin].foreign and len({b.change.amc for b in found}) >= MIN_AMCS
    ]
    listed.sort(key=lambda item: (-sum(b.rise_pct for b in item[1]), -len(item[1]), item[0].isin))
    return tuple(
        Conviction(stock, rank, found, tallies[stock.isin])
        for rank, (stock, found) in enumerate(listed[:LIST_SIZE], start=1)
    )


@dataclass(frozen=True)
class SchemeLine:
    change: SchemeChange
    buy: BuyStreak | None


def _allocation(change: SchemeChange) -> Decimal:
    """The weight this month, or the month before's for a stock the scheme no longer holds."""
    if change.weight_pct is not None:
        return change.weight_pct
    return change.previous_weight_pct or Decimal(0)


def stock_schemes(changes: Iterable[SchemeChange], earlier: Earlier) -> tuple[SchemeLine, ...]:
    """One stock's compared schemes: conviction buys first by rise, each with its streak, then
    the rest by status, larger allocation first.
    """
    found = [(change, conviction_buy(change)) for change in changes]
    bought = [buy for _, buy in found if buy is not None]
    rest = sorted(
        (SchemeLine(change, None) for change, buy in found if buy is None),
        key=lambda line: (
            _OTHERS_ORDER.index(line.change.status),
            -_allocation(line.change),
            line.change.scheme,
        ),
    )
    return (
        *(SchemeLine(buy.change, _with_streak(buy, earlier)) for buy in _by_rise(bought)),
        *rest,
    )
