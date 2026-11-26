"""The monthly fund picks plan as pure functions: when the day's advice may be frozen into a
plan, the plan's lines from `method.advise`, the method's actions again from stored lines, what
Groww shows of each step, and the plan's costs. No database, no clock.

A plan is `method.advise()`'s output on the day it is built, stored whole with each stock's
standing in that day's list. Nothing resizes a step afterwards, so a sale already placed does
not shrink the buys, and a corrected list never changes what a plan says.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from enum import StrEnum

from alphapulse.models.enums import PlanAction, PlanHoldWhy, PlanSizing, PlanTaxRefusal
from alphapulse.picks import method
from alphapulse.picks.charges import Side, charges
from alphapulse.picks.method import (
    Action,
    Add,
    Advice,
    BelowOneShare,
    Buy,
    Changes,
    Close,
    Held,
    Hold,
    HoldWhy,
    Keep,
    NoBudget,
    NoPrice,
    Pick,
    Ranked,
    Sell,
    Shares,
    Stock,
    Trim,
)

# The constants of `method` that size a plan. A plan built under other constants is out of date.
RULE = f"{method.LIST_SIZE}/{method.EXIT_RANK}/{method.MAX_WEIGHT_PCT}/{method.BAND_PCT}"
# Holdings of fund month M are public by about the 10th of month M+1, so the list after M is
# due about the 10th of M+2.
NEXT_LIST_DAY = 10
MONEY = Decimal("0.0001")
HUNDREDTH = Decimal("0.01")
ZERO = Decimal(0)
SALES = (PlanAction.SELL, PlanAction.TRIM)


class PlanWaiting(StrEnum):
    """Why there is no plan for the current list yet."""

    NO_GROWW_SYNC = "no_groww_sync"
    STALE_GROWW_SYNC = "stale_groww_sync"
    # Groww listed a holding the sync could not save, such as an ISIN the app does not know.
    INCOMPLETE_GROWW_SYNC = "incomplete_groww_sync"
    MISSING_CLOSE = "missing_close"
    # A split or bonus went ex after a stock's basis day (the earlier of its last close and two
    # sessions before Groww's holdings day) and by today, so its price and its share count may
    # be on different bases.
    SPLIT_PENDING = "split_pending"
    NO_STOCK_MONEY = "no_stock_money"
    # Every condition holds, and the `picks_plan` job builds it on its next run.
    NOT_BUILT = "not_built"


def money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, ROUND_HALF_EVEN)


def groww_waiting(
    holdings_as_of: date | None, previous_session: date, *, unsaved: bool = False
) -> PlanWaiting | None:
    """Why Groww's holdings cannot be trusted as his whole book today, or None when they can:
    a sync from the previous trading session or later that saved every holding it listed.
    """
    if holdings_as_of is None:
        return PlanWaiting.NO_GROWW_SYNC
    if holdings_as_of < previous_session:
        return PlanWaiting.STALE_GROWW_SYNC
    if unsaved:
        return PlanWaiting.INCOMPLETE_GROWW_SYNC
    return None


def waiting(
    advice: Advice,
    holdings_as_of: date | None,
    previous_session: date,
    *,
    unsaved: bool = False,
    splitting: bool = False,
) -> PlanWaiting | None:
    """Why the advice cannot be frozen into a plan, or None when it can. A plan needs Groww's
    holdings, all of them, from the previous trading session or later, so it does not tell him
    to buy what he already owns, and a close for every pick and holding on the same basis as
    the share count, so it never freezes a missing or mismatched price. `unsaved` is a holding
    the latest sync could not save, `splitting` a split or bonus between a close and the sync.
    """
    found = groww_waiting(holdings_as_of, previous_session, unsaved=unsaved)
    if found is not None:
        return found
    if splitting:
        return PlanWaiting.SPLIT_PENDING
    unpriced = any(
        (isinstance(a, Buy) and isinstance(a.sizing, NoPrice))
        or (isinstance(a, Hold) and a.why is HoldWhy.NO_PRICE)
        for a in advice.actions
    )
    if unpriced or advice.budget.unpriced:
        return PlanWaiting.MISSING_CLOSE
    if any(isinstance(a, Buy) and isinstance(a.sizing, NoBudget) for a in advice.actions):
        return PlanWaiting.NO_STOCK_MONEY
    return None


@dataclass(frozen=True)
class Line:
    """One action of a plan, as the `picks_plan_line` row stores it."""

    position: int
    isin: str
    instrument_id: int | None
    name: str
    symbol: str | None
    action: PlanAction
    sizing: PlanSizing | None
    shares: Decimal | None
    price: Decimal | None
    price_day: date | None
    amount: Decimal | None
    target_value: Decimal | None
    held_quantity: Decimal | None
    expected_quantity: Decimal | None
    average_price: Decimal | None
    current_weight_pct: Decimal | None
    target_weight_pct: Decimal | None
    uncapped_weight_pct: Decimal | None
    hold_why: PlanHoldWhy | None
    charges: Decimal | None
    # The stock's standing in the list the plan was built from. None for a sale of a stock no
    # fund holds.
    rank: int | None = None
    previous_rank: int | None = None
    total_weight_pct: Decimal | None = None
    schemes: int | None = None
    amcs: int | None = None
    share_pct: Decimal | None = None
    added: int | None = None
    increased: int | None = None
    reduced: int | None = None
    removed: int | None = None
    industry: str | None = None
    short_gain: Decimal | None = None
    long_gain: Decimal | None = None
    tax_refused: str | None = None
    tax_refused_kind: PlanTaxRefusal | None = None
    long_term_on: date | None = None
    long_term_shares: Decimal | None = None
    wait_saves: Decimal | None = None
    placed_at: datetime | None = field(default=None)

    @property
    def sized(self) -> bool:
        """A step he can place: a sale, an add, or a buy of at least one share."""
        return self.action in (PlanAction.SELL, PlanAction.TRIM, PlanAction.ADD) or (
            self.sizing is PlanSizing.SHARES
        )


def _priced(close: Close | None) -> Close:
    if close is None:
        raise ValueError("a plan is built only when every pick and holding has a close")
    return close


def _standing(ranked: Ranked | None) -> dict[str, object]:
    if ranked is None:
        return {}
    stock = ranked.stock
    return {
        "rank": ranked.rank,
        "previous_rank": ranked.previous_rank,
        "total_weight_pct": stock.total_weight_pct,
        "schemes": stock.schemes,
        "amcs": stock.amcs,
        "share_pct": stock.share_pct,
        "added": stock.changes.added,
        "increased": stock.changes.increased,
        "reduced": stock.changes.reduced,
        "removed": stock.changes.removed,
        "industry": stock.industry,
    }


def _of_pick(pick: Pick) -> dict[str, object]:
    stock = pick.ranked.stock
    return _standing(pick.ranked) | {
        "isin": stock.isin,
        "instrument_id": stock.instrument_id,
        "name": stock.name,
        "symbol": stock.symbol,
        "target_weight_pct": pick.target_weight_pct,
        "uncapped_weight_pct": pick.uncapped_weight_pct,
    }


def _of_held(held: Held) -> dict[str, object]:
    close = _priced(held.close)
    return {
        "isin": held.isin,
        "instrument_id": held.instrument_id,
        "name": held.name,
        "symbol": held.symbol,
        "held_quantity": held.quantity,
        "average_price": held.average_price,
        "price": close.price,
        "price_day": close.day,
    }


EMPTY: dict[str, object] = {
    "sizing": None,
    "shares": None,
    "price": None,
    "price_day": None,
    "amount": None,
    "target_value": None,
    "held_quantity": None,
    "expected_quantity": None,
    "average_price": None,
    "current_weight_pct": None,
    "target_weight_pct": None,
    "uncapped_weight_pct": None,
    "hold_why": None,
    "charges": None,
}


def _step(side: Side, shares: Shares) -> dict[str, object]:
    amount = money(shares.amount)
    return {
        "shares": Decimal(shares.count),
        "amount": amount,
        "charges": charges(side, amount).total,
    }


def _line(position: int, action: Action) -> Line:
    fields: dict[str, object] = {**EMPTY, "position": position}
    match action:
        case Sell(standing=standing, held=held, current_weight_pct=current):
            amount = money(held.quantity * _priced(held.close).price)
            fields |= (
                _of_held(held)
                | _standing(standing)
                | {
                    "action": PlanAction.SELL,
                    "shares": held.quantity,
                    "amount": amount,
                    "expected_quantity": ZERO,
                    "current_weight_pct": current,
                    "charges": charges(Side.SELL, amount).total,
                }
            )
        case Trim(pick=pick, held=held, shares=shares, current_weight_pct=current):
            fields |= (
                _of_held(held)
                | _of_pick(pick)
                | _step(Side.SELL, shares)
                | {
                    "action": PlanAction.TRIM,
                    "expected_quantity": held.quantity - shares.count,
                    "current_weight_pct": current,
                }
            )
        case Add(pick=pick, held=held, shares=shares, current_weight_pct=current):
            fields |= (
                _of_held(held)
                | _of_pick(pick)
                | _step(Side.BUY, shares)
                | {
                    "action": PlanAction.ADD,
                    "expected_quantity": held.quantity + shares.count,
                    "current_weight_pct": current,
                }
            )
        case Buy(pick=pick, target_value=target, sizing=Shares() as shares):
            fields |= (
                _of_pick(pick)
                | _step(Side.BUY, shares)
                | {
                    "action": PlanAction.BUY,
                    "sizing": PlanSizing.SHARES,
                    "price": shares.close.price,
                    "price_day": shares.close.day,
                    "target_value": None if target is None else money(target),
                    "held_quantity": ZERO,
                    "expected_quantity": Decimal(shares.count),
                    "current_weight_pct": ZERO,
                }
            )
        case Buy(pick=pick, target_value=target, sizing=BelowOneShare(close=close)):
            fields |= _of_pick(pick) | {
                "action": PlanAction.BUY,
                "sizing": PlanSizing.BELOW_ONE_SHARE,
                "price": close.price,
                "price_day": close.day,
                "target_value": None if target is None else money(target),
                "held_quantity": ZERO,
                "current_weight_pct": ZERO,
            }
        case Buy():
            raise ValueError("a plan is built only when every buy is sized")
        case Hold(pick=pick, held=held, why=why, current_weight_pct=current):
            fields |= (
                _of_held(held)
                | _of_pick(pick)
                | {
                    "action": PlanAction.HOLD,
                    "expected_quantity": held.quantity,
                    "current_weight_pct": current,
                    "hold_why": PlanHoldWhy(why.value),
                }
            )
        case Keep(standing=standing, held=held):
            fields |= (
                _of_held(held)
                | _standing(standing)
                | {
                    "action": PlanAction.KEEP,
                    "expected_quantity": held.quantity,
                }
            )
    return Line(**fields)  # type: ignore[arg-type]


def lines(advice: Advice) -> tuple[Line, ...]:
    """The plan's lines, in the advice's order."""
    return tuple(_line(position, action) for position, action in enumerate(advice.actions))


def _close(line: Line) -> Close:
    if line.price is None or line.price_day is None:
        raise ValueError(f"plan line {line.isin} has no price")
    return Close(line.price_day, line.price)


def _held(line: Line) -> Held:
    if line.instrument_id is None or line.held_quantity is None:
        raise ValueError(f"plan line {line.isin} is not a holding")
    return Held(
        isin=line.isin,
        name=line.name,
        symbol=line.symbol,
        instrument_id=line.instrument_id,
        quantity=line.held_quantity,
        average_price=line.average_price,
        close=_close(line),
    )


def _count(line: Line) -> int:
    if line.shares is None:
        raise ValueError(f"plan line {line.isin} has no share count")
    return int(line.shares)


def _weight(value: Decimal | None) -> Decimal:
    """A stored weight to the method's two places, as the live advice states it."""
    if value is None:
        raise ValueError("a pick's line has its weights")
    return value.quantize(HUNDREDTH)


def _ranked(line: Line) -> Ranked | None:
    """The stock's standing as the line stored it. The figures the screen never shows are left
    empty.
    """
    if line.rank is None:
        return None
    if (
        line.total_weight_pct is None
        or line.schemes is None
        or line.amcs is None
        or line.share_pct is None
        or line.added is None
        or line.increased is None
        or line.reduced is None
        or line.removed is None
        or line.industry is None
    ):
        raise ValueError(f"plan line {line.isin} has a rank but not its standing")
    stock = Stock(
        isin=line.isin,
        name=line.name,
        industry=line.industry,
        foreign=False,
        total_weight_pct=line.total_weight_pct,
        schemes=line.schemes,
        amcs=line.amcs,
        value_crore=ZERO,
        share_pct=line.share_pct,
        changes=Changes(line.added, line.increased, line.reduced, line.removed),
        previous_total_weight_pct=None,
        previous_schemes=None,
        instrument_id=line.instrument_id,
        symbol=line.symbol,
    )
    return Ranked(stock, line.rank, line.previous_rank)


def actions(stored: Sequence[Line]) -> tuple[Action, ...]:
    """The method's actions again from a plan's lines alone, with each stock's standing in the
    list the plan was built from.
    """
    found: list[Action] = []
    for line in stored:
        standing = _ranked(line)
        if line.action is PlanAction.SELL:
            current = line.current_weight_pct
            found.append(Sell(standing, _held(line), None if current is None else _weight(current)))
            continue
        if standing is None:
            raise ValueError(f"plan line {line.isin} is a {line.action.value} with no standing")
        if line.action is PlanAction.KEEP:
            found.append(Keep(standing, _held(line)))
            continue
        pick = Pick(standing, _weight(line.target_weight_pct), _weight(line.uncapped_weight_pct))
        current = _weight(line.current_weight_pct)
        match line.action:
            case PlanAction.BUY:
                sizing = (
                    Shares(_count(line), _close(line))
                    if line.sizing is PlanSizing.SHARES
                    else BelowOneShare(_close(line))
                )
                found.append(Buy(pick, line.target_value, sizing))
            case PlanAction.ADD:
                found.append(Add(pick, _held(line), Shares(_count(line), _close(line)), current))
            case PlanAction.TRIM:
                found.append(Trim(pick, _held(line), Shares(_count(line), _close(line)), current))
            case PlanAction.HOLD:
                if line.hold_why is None:
                    raise ValueError(f"plan line {line.isin} holds with no reason")
                found.append(Hold(pick, _held(line), HoldWhy(line.hold_why.value), current))
    return tuple(found)


@dataclass(frozen=True)
class Groww:
    """What Groww's holdings show of one step."""

    # None before a Groww sync after the plan was built.
    quantity: Decimal | None
    done: bool
    # The quantity moved, but not to done, or moved the wrong way.
    differs: bool
    # The shares still to sell or buy when the quantity moved the right way but not all of it.
    left: Decimal | None = None


def groww(line: Line, quantity: Decimal | None, split: bool) -> Groww:
    """`split` is a split or bonus since the close the step was priced on, which changes Groww's
    count with no trade, so the count no longer says whether the step was placed. A full sale
    Groww shows at none is done all the same.
    """
    held, expected = line.held_quantity, line.expected_quantity
    if quantity is None or held is None or expected is None:
        return Groww(quantity, False, False)
    if split:
        sold = line.action is PlanAction.SELL and quantity == 0
        return Groww(quantity, sold, not sold)
    if not line.sized:
        return Groww(quantity, False, quantity != held)
    if line.action in SALES:
        done = quantity <= expected
        left = quantity - expected if expected < quantity < held else None
    else:
        done = quantity >= expected
        left = expected - quantity if held < quantity < expected else None
    return Groww(quantity, done, quantity != held and not done, left)


@dataclass(frozen=True)
class Costs:
    """The plan's money at its prices."""

    sales: Decimal
    sale_charges: Decimal
    buys: Decimal
    buy_charges: Decimal
    # The money he said was waiting in Groww when the plan was built.
    cash: Decimal

    @property
    def cash_needed(self) -> Decimal:
        """New money the buys need beyond the sales' proceeds and the cash. Negative is cash
        left over.
        """
        return self.buys + self.buy_charges - (self.sales - self.sale_charges) - self.cash


def _sum(values: Iterable[Decimal | None]) -> Decimal:
    return sum((value or ZERO for value in values), ZERO)


def costs(stored: Sequence[Line], cash: Decimal) -> Costs:
    sales = [line for line in stored if line.sized and line.action in SALES]
    buys = [line for line in stored if line.sized and line.action not in SALES]
    return Costs(
        sales=_sum(line.amount for line in sales),
        sale_charges=_sum(line.charges for line in sales),
        buys=_sum(line.amount for line in buys),
        buy_charges=_sum(line.charges for line in buys),
        cash=cash,
    )


def cash_after(stored: Sequence[Line], cash: Decimal) -> dict[str, Decimal]:
    """For each buy and add, the cash left after it and the buys before it, from the cash and
    the sales net of their charges, at the plan's prices.
    """
    spent = costs(stored, cash)
    left = cash + spent.sales - spent.sale_charges
    found = {}
    for line in stored:
        if line.sized and line.action not in SALES:
            left -= _sum((line.amount, line.charges))
            found[line.isin] = left
    return found


def match_pct(advice: Iterable[Action]) -> Decimal | None:
    """How much of the money the plan spreads is already where the list puts it: the sum over
    the picks of the smaller of his share and the target, both percents of the one budget, his
    stated cash included. None when a held pick has no close.
    """
    total = ZERO
    for action in advice:
        match action:
            case Buy():
                continue
            case (
                Add(pick=pick, current_weight_pct=current)
                | Trim(pick=pick, current_weight_pct=current)
            ):
                total += min(current, pick.target_weight_pct)
            case Hold(pick=pick, current_weight_pct=current):
                if current is None:
                    return None
                total += min(current, pick.target_weight_pct)
    return total.quantize(HUNDREDTH)


def drift_pct(plan_price: Decimal | None, close: Decimal | None) -> Decimal | None:
    """The latest close against the plan's price, in percent."""
    if plan_price is None or close is None or plan_price == 0:
        return None
    return ((close - plan_price) * 100 / plan_price).quantize(HUNDREDTH)


def next_list_due(month: date) -> date:
    later = month.month + 1
    return date(month.year + later // 12, later % 12 + 1, NEXT_LIST_DAY)


def done(stored: Sequence[Line], shown: Mapping[str, Groww]) -> int:
    """Steps ticked as placed or that Groww shows done."""
    return sum(
        1 for line in stored if line.sized and (line.placed_at is not None or shown[line.isin].done)
    )
