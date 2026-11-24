"""The fund conviction rule, whole: which stocks India's fund managers kept buying, and how far
each scheme raised its allocation. Pure: no database, no clock, no I/O.

Whether a scheme added, increased, reduced, removed or held a stock is the mutual fund consensus
build's call, made on split-adjusted share counts. This rule only reads it. `method` does not
import this module and this module does not import `method`, so conviction never changes a pick
or an action.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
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
)

_OTHERS_ORDER = (
    SchemeChangeStatus.INCREASED,
    SchemeChangeStatus.ADDED,
    SchemeChangeStatus.HELD,
    SchemeChangeStatus.REDUCED,
    SchemeChangeStatus.REMOVED,
)
_BUILT_HERE = object()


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
    # Outside the sectoral and thematic category.
    diversified: bool
    status: SchemeChangeStatus
    previous_weight_pct: Decimal | None
    weight_pct: Decimal | None
    shares_change_pct: Decimal | None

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


@dataclass(frozen=True)
class Tally:
    """How the stock's other compared schemes moved, shown beside it and never scored."""

    # Schemes compared that held it the month before: every status but added.
    holders: int
    # Reduced or removed.
    cut: int
    # Added: bought for the first time.
    first_bought: int


@dataclass(frozen=True)
class Conviction:
    stock: Stock
    # 1 has the most points added.
    rank: int
    # Largest rise first.
    buys: tuple[ConvictionBuy, ...]
    tally: Tally

    @property
    def rise_pct(self) -> Decimal:
        return sum((b.rise_pct for b in self.buys), Decimal(0))

    @property
    def amcs(self) -> int:
        return len({b.change.amc for b in self.buys})

    @property
    def sectoral(self) -> int:
        """Buying schemes that are sectoral or thematic."""
        return sum(1 for b in self.buys if not b.change.diversified)

    @property
    def largest(self) -> ConvictionBuy:
        return self.buys[0]


def _by_rise(buys: Iterable[ConvictionBuy]) -> tuple[ConvictionBuy, ...]:
    return tuple(sorted(buys, key=lambda b: (-b.rise_pct, b.change.scheme, b.change.category)))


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
    buy: ConvictionBuy | None


def stock_schemes(changes: Iterable[SchemeChange]) -> tuple[SchemeLine, ...]:
    """One stock's compared schemes: conviction buys first by rise, then the rest by status,
    larger allocation first.
    """
    lines = [SchemeLine(change, conviction_buy(change)) for change in changes]
    bought = [line.buy for line in lines if line.buy is not None]
    rest = sorted(
        (line for line in lines if line.buy is None),
        key=lambda line: (
            _OTHERS_ORDER.index(line.change.status),
            -(line.change.weight_pct or line.change.previous_weight_pct or Decimal(0)),
            line.change.scheme,
        ),
    )
    return (*(SchemeLine(buy.change, buy) for buy in _by_rise(bought)), *rest)
