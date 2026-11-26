"""The Overview's figures as pure functions: the money by kind, the shares of a whole, and the
tax-free allowance. The queries in `alphapulse.overview.read` gather their inputs.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum

MONEY = Decimal("0.01")
PERCENT = Decimal("0.01")
# A stock with no sector in the app's sector map; never the sector a warning names.
NO_SECTOR = "No sector"
HUNDRED = Decimal(100)
ZERO = Decimal(0)
# A sector above this share of his stock value gets one plain line.
SECTOR_WARN_PCT = Decimal(25)
TOP_HOLDINGS = 10
SOON_DAYS = 60
SOON_SHOWN = 5


class MoneyKind(StrEnum):
    """What a holding is, for the ring of where his money is. The order is the legend's."""

    FUND_LIST = "fund_list"
    TREND_CALM = "trend_calm"
    BOTH = "both"
    OTHER_STOCK = "other_stock"
    MUTUAL_FUND = "mutual_fund"
    GOLD_SILVER = "gold_silver"


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, ROUND_HALF_EVEN)


def percent(part: Decimal, whole: Decimal, places: Decimal = PERCENT) -> Decimal:
    if whole == 0:
        return ZERO
    with localcontext() as context:
        context.prec = 60
        return (part / whole * HUNDRED).quantize(places, ROUND_HALF_EVEN)


def kind_of(
    *, scheme: bool, metal: bool, isin: str | None, fund_list: set[str], trend_calm: set[str]
) -> MoneyKind:
    if scheme:
        return MoneyKind.MUTUAL_FUND
    if metal:
        return MoneyKind.GOLD_SILVER
    listed = isin in fund_list
    ruled = isin in trend_calm
    if listed and ruled:
        return MoneyKind.BOTH
    if listed:
        return MoneyKind.FUND_LIST
    if ruled:
        return MoneyKind.TREND_CALM
    return MoneyKind.OTHER_STOCK


@dataclass(frozen=True)
class Share:
    label: str
    value: Decimal
    percent: Decimal


def by_kind(items: Iterable[tuple[MoneyKind, Decimal]]) -> list[Share]:
    """Every kind that holds money, in `MoneyKind` order, with its percent of the whole."""
    totals: dict[MoneyKind, Decimal] = {}
    for kind, value in items:
        totals[kind] = totals.get(kind, ZERO) + value
    whole = sum(totals.values(), ZERO)
    return [
        Share(kind.value, money(totals[kind]), percent(totals[kind], whole))
        for kind in MoneyKind
        if totals.get(kind, ZERO) > 0
    ]


def largest_first(
    items: Iterable[tuple[str, Decimal]], whole: Decimal | None = None
) -> list[Share]:
    """Labels summed, largest first, then by label, each with its percent of `whole`, which is
    the sum of the items unless given.
    """
    totals: dict[str, Decimal] = {}
    for label, value in items:
        totals[label] = totals.get(label, ZERO) + value
    base = sum(totals.values(), ZERO) if whole is None else whole
    ordered = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0].lower()))
    return [Share(label, money(value), percent(value, base)) for label, value in ordered]


def concentrated(sectors: Sequence[Share]) -> Share | None:
    """The largest named sector when it is above `SECTOR_WARN_PCT` of the stock value."""
    named = [share for share in sectors if share.label != NO_SECTOR]
    if named and named[0].percent > SECTOR_WARN_PCT:
        return named[0]
    return None


@dataclass(frozen=True)
class Allowance:
    """The year's tax-free allowance on long-term equity gains, after set-off."""

    allowance: Decimal
    used: Decimal
    # The long-term equity gains after set-off that the allowance does not cover.
    above: Decimal

    @property
    def left(self) -> Decimal:
        return self.allowance - self.used


def allowance_used(allowance: Decimal, remaining: Iterable[Decimal]) -> Allowance:
    """`remaining` is what each long-term equity charge keeps after its losses and set-off."""
    gains = sum((max(ZERO, value) for value in remaining), ZERO)
    used = min(allowance, gains)
    return Allowance(money(allowance), money(used), money(gains - used))


@dataclass(frozen=True)
class SoonLot:
    name: str
    long_term_on: date
    quantity: Decimal
    gain: Decimal
    # A mutual fund's units, not shares.
    units: bool = False


def turning_soon(lots: Iterable[SoonLot], today: date) -> list[SoonLot]:
    """Lots at a gain that turn long-term after today and within `SOON_DAYS`, soonest first,
    at most `SOON_SHOWN`.
    """
    found = [
        lot for lot in lots if lot.gain > 0 and 0 < (lot.long_term_on - today).days <= SOON_DAYS
    ]
    found.sort(key=lambda lot: (lot.long_term_on, -lot.gain, lot.name.lower()))
    return found[:SOON_SHOWN]
