"""FIFO tax lots for one holding in one account, folded from that holding's ledger events.

`replay` is pure: the same events give the same lots, matches and issues, whatever order
they arrive in. Rebuilding from the whole ledger is how an import stays safe to rerun.

Order within one date: corporate actions first, because entitlement is fixed on holdings at
the start of the ex-date. Then acquisitions, then disposals, so a same-day buy and sell
does not look like a short sale. Within each group, events with an execution time come
first in time order, then the rest, and the transaction or action id breaks ties.

FIFO takes the lot with the earliest acquisition date first, then the lot created first.
A lot acquired after the sale date, such as a bonus lot not yet allotted, cannot be sold.

Rounding. Money is kept to 4 places and quantities to 6, the schema's scales. Inputs with
more places are rejected. A lot's cost and fees are shared over its matches by cumulative
rounding: after a match takes the lot from `c0` to `c1` units consumed, its share is
`round(cost * c1 / original) - round(cost * c0 / original)`, half to even. The shares of a
fully sold lot therefore add up to its cost exactly, and an open lot's remaining cost is
the cost minus what its matches took. A sale's proceeds and fees are shared over its
matches the same way, over the quantity sold.

Corporate actions. Each held lot is entitled to `remaining * ratio_to / ratio_from` new
units. Entitlements are rounded down to 6 places and the leftover millionths of a unit,
up to the rounded-down total, go one each to the lots with the largest dropped fraction,
earlier lot first. A split replaces each held lot with a successor that keeps the
acquisition date and locked date, and takes over the unsold cost and fees. A bonus
adds a zero-cost lot acquired on the allotment date and linked to its parent lot. Cash
paid in lieu of a fractional entitlement is not modelled here: record it as a sale of the
fraction, which the lots then cover.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from math import floor
from typing import NewType, assert_never

from alphapulse.lots.periods import add_months

TransactionId = NewType("TransactionId", int)
ActionId = NewType("ActionId", int)

MONEY_PLACES = 4
PRICE_PLACES = 8
QUANTITY_PLACES = 6

type Origin = FromTransaction | FromAction


@dataclass(frozen=True)
class FromTransaction:
    transaction: TransactionId


@dataclass(frozen=True)
class FromAction:
    action: ActionId
    parent: Origin


@dataclass(frozen=True)
class Acquisition:
    """A buy, a fund purchase or SIP instalment, a switch in, or a dividend reinvestment.

    `amount` is the cost of the units before fees: the trade value for shares, the amount
    invested for fund units.
    """

    id: TransactionId
    on: date
    quantity: Decimal
    amount: Decimal
    fees: Decimal = Decimal(0)
    at: datetime | None = None


@dataclass(frozen=True)
class Disposal:
    """A sell, a redemption or a switch out. `amount` is the gross proceeds."""

    id: TransactionId
    on: date
    quantity: Decimal
    amount: Decimal
    fees: Decimal = Decimal(0)
    at: datetime | None = None


@dataclass(frozen=True)
class Split:
    """Every `ratio_from` units held become `ratio_to` units."""

    id: ActionId
    ex_date: date
    ratio_from: int
    ratio_to: int


@dataclass(frozen=True)
class Bonus:
    """Every `ratio_from` units held receive `ratio_to` new units, allotted on `allotted_on`."""

    id: ActionId
    ex_date: date
    allotted_on: date
    ratio_from: int
    ratio_to: int


@dataclass(frozen=True)
class Reversal:
    """A statement row that cancels an earlier transaction, such as a rejected purchase."""

    id: TransactionId
    on: date
    reverses: TransactionId
    quantity: Decimal


type Event = Acquisition | Disposal | Split | Bonus | Reversal
type _Applied = Acquisition | Disposal | Split | Bonus


@dataclass(frozen=True)
class Lot:
    origin: Origin
    acquired_on: date
    original_quantity: Decimal
    remaining_quantity: Decimal
    cost: Decimal
    fees: Decimal
    remaining_cost: Decimal
    remaining_fees: Decimal
    locked_until: date | None

    @property
    def unit_cost(self) -> Decimal:
        return _round(Fraction(self.cost) / Fraction(self.original_quantity), PRICE_PLACES)


@dataclass(frozen=True)
class Match:
    """The part of one lot that one disposal used up, with its share of every amount."""

    sale: TransactionId
    lot: Origin
    quantity: Decimal
    acquired_on: date
    sold_on: date
    proceeds: Decimal
    sale_fees: Decimal
    cost: Decimal
    acquisition_fees: Decimal


class IssueKind(StrEnum):
    INVALID_EVENT = "invalid_event"
    DUPLICATE_EVENT = "duplicate_event"
    OVERSELL = "oversell"
    ACTION_ON_EMPTY_POSITION = "action_on_empty_position"
    UNMATCHED_REVERSAL = "unmatched_reversal"


@dataclass(frozen=True)
class Issue:
    """Why the ledger does not add up. Any issue leaves the holding unreconciled."""

    kind: IssueKind
    event: Event
    message: str


@dataclass(frozen=True)
class LotBook:
    lots: tuple[Lot, ...]
    matches: tuple[Match, ...]
    issues: tuple[Issue, ...]


def replay(events: Iterable[Event], *, lock_months: int | None = None) -> LotBook:
    """Fold one holding's events into lots. `lock_months` sets each new lot's locked date."""
    state = _State(lock_months)
    for event in _prepare(events, state.issues):
        _apply(state, event)
    return LotBook(
        lots=tuple(lot.freeze() for lot in state.lots),
        matches=tuple(state.matches),
        issues=tuple(state.issues),
    )


@dataclass
class _OpenLot:
    origin: Origin
    acquired_on: date
    original: Decimal
    remaining: Decimal
    cost: Decimal
    fees: Decimal
    locked_until: date | None

    def remaining_share(self, total: Decimal) -> Decimal:
        consumed = self.original - self.remaining
        return total - _round(Fraction(total) * Fraction(consumed) / Fraction(self.original))

    def consume(self, quantity: Decimal) -> tuple[Decimal, Decimal]:
        before = self.original - self.remaining
        self.remaining -= quantity
        after = before + quantity
        return (
            _share(self.cost, before, after, self.original),
            _share(self.fees, before, after, self.original),
        )

    def freeze(self) -> Lot:
        return Lot(
            origin=self.origin,
            acquired_on=self.acquired_on,
            original_quantity=self.original,
            remaining_quantity=self.remaining,
            cost=self.cost,
            fees=self.fees,
            remaining_cost=self.remaining_share(self.cost),
            remaining_fees=self.remaining_share(self.fees),
            locked_until=self.locked_until,
        )


@dataclass
class _State:
    lock_months: int | None
    lots: list[_OpenLot] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    def held_on(self, day: date) -> list[_OpenLot]:
        held = [lot for lot in self.lots if lot.remaining > 0 and lot.acquired_on <= day]
        return sorted(held, key=lambda lot: lot.acquired_on)

    def flag(self, kind: IssueKind, event: Event, message: str) -> None:
        self.issues.append(Issue(kind, event, message))


def _apply(state: _State, event: _Applied) -> None:
    match event:
        case Acquisition():
            locked_until = None
            if state.lock_months is not None:
                locked_until = add_months(event.on, state.lock_months)
            state.lots.append(
                _OpenLot(
                    origin=FromTransaction(event.id),
                    acquired_on=event.on,
                    original=event.quantity,
                    remaining=event.quantity,
                    cost=event.amount,
                    fees=event.fees,
                    locked_until=locked_until,
                )
            )
        case Disposal():
            _dispose(state, event)
        case Split():
            _split(state, event)
        case Bonus():
            _bonus(state, event)
        case _:
            assert_never(event)


def _dispose(state: _State, sale: Disposal) -> None:
    matched = Decimal(0)
    for lot in state.held_on(sale.on):
        if matched == sale.quantity:
            break
        quantity = min(lot.remaining, sale.quantity - matched)
        cost, fees = lot.consume(quantity)
        before, matched = matched, matched + quantity
        state.matches.append(
            Match(
                sale=sale.id,
                lot=lot.origin,
                quantity=quantity,
                acquired_on=lot.acquired_on,
                sold_on=sale.on,
                proceeds=_share(sale.amount, before, matched, sale.quantity),
                sale_fees=_share(sale.fees, before, matched, sale.quantity),
                cost=cost,
                acquisition_fees=fees,
            )
        )
    if matched < sale.quantity:
        state.flag(
            IssueKind.OVERSELL,
            sale,
            f"sold {sale.quantity} on {sale.on} but held {matched}; "
            f"{sale.quantity - matched} units have no lot",
        )


def _split(state: _State, split: Split) -> None:
    held = state.held_on(split.ex_date)
    if not held:
        state.flag(IssueKind.ACTION_ON_EMPTY_POSITION, split, f"nothing held on {split.ex_date}")
        return
    quantities = _apportion([lot.remaining for lot in held], split.ratio_to, split.ratio_from)
    if not all(quantities):
        state.flag(IssueKind.INVALID_EVENT, split, "the split leaves a lot with no units")
        return
    for parent, quantity in zip(held, quantities, strict=True):
        state.lots.append(
            _OpenLot(
                origin=FromAction(split.id, parent.origin),
                acquired_on=parent.acquired_on,
                original=quantity,
                remaining=quantity,
                cost=parent.remaining_share(parent.cost),
                fees=parent.remaining_share(parent.fees),
                locked_until=parent.locked_until,
            )
        )
        parent.remaining = Decimal(0)


def _bonus(state: _State, bonus: Bonus) -> None:
    held = state.held_on(bonus.ex_date)
    if not held:
        state.flag(IssueKind.ACTION_ON_EMPTY_POSITION, bonus, f"nothing held on {bonus.ex_date}")
        return
    quantities = _apportion([lot.remaining for lot in held], bonus.ratio_to, bonus.ratio_from)
    for parent, quantity in zip(held, quantities, strict=True):
        if quantity:
            state.lots.append(
                _OpenLot(
                    origin=FromAction(bonus.id, parent.origin),
                    acquired_on=bonus.allotted_on,
                    original=quantity,
                    remaining=quantity,
                    cost=Decimal(0),
                    fees=Decimal(0),
                    locked_until=None,
                )
            )


def _prepare(events: Iterable[Event], issues: list[Issue]) -> list[_Applied]:
    seen: set[tuple[bool, int]] = set()
    kept: dict[TransactionId, Acquisition | Disposal] = {}
    actions: list[Split | Bonus] = []
    reversals: list[Reversal] = []
    for event in events:
        problem = _invalid(event)
        identity = (isinstance(event, Split | Bonus), event.id)
        if problem:
            issues.append(Issue(IssueKind.INVALID_EVENT, event, problem))
        elif identity in seen:
            issues.append(Issue(IssueKind.DUPLICATE_EVENT, event, f"id {event.id} seen before"))
        else:
            seen.add(identity)
            match event:
                case Acquisition() | Disposal():
                    kept[event.id] = event
                case Split() | Bonus():
                    actions.append(event)
                case Reversal():
                    reversals.append(event)
                case _:
                    assert_never(event)

    for reversal in sorted(reversals, key=lambda reversal: (reversal.on, reversal.id)):
        target = kept.get(reversal.reverses)
        problem = _unmatched(reversal, target)
        if problem:
            issues.append(Issue(IssueKind.UNMATCHED_REVERSAL, reversal, problem))
        else:
            del kept[reversal.reverses]

    return sorted([*actions, *kept.values()], key=_order)


def _invalid(event: Event) -> str | None:
    match event:
        case Acquisition() | Disposal():
            if not _fits(event.quantity, QUANTITY_PLACES) or event.quantity <= 0:
                return f"quantity {event.quantity} is not a positive {QUANTITY_PLACES}-place number"
            for name, value in (("amount", event.amount), ("fees", event.fees)):
                if not _fits(value, MONEY_PLACES) or value < 0:
                    return f"{name} {value} is not a non-negative {MONEY_PLACES}-place number"
        case Split() | Bonus():
            if event.ratio_from <= 0 or event.ratio_to <= 0:
                return f"ratio {event.ratio_from}:{event.ratio_to} is not positive"
            if isinstance(event, Bonus) and event.allotted_on < event.ex_date:
                return f"allotted on {event.allotted_on}, before the ex-date {event.ex_date}"
        case Reversal():
            if not _fits(event.quantity, QUANTITY_PLACES) or event.quantity <= 0:
                return f"quantity {event.quantity} is not a positive {QUANTITY_PLACES}-place number"
        case _:
            assert_never(event)
    return None


def _unmatched(reversal: Reversal, target: Acquisition | Disposal | None) -> str | None:
    if target is None:
        return f"transaction {reversal.reverses} is missing, invalid or already reversed"
    if target.quantity != reversal.quantity:
        return f"reverses {reversal.quantity} units, transaction {target.id} has {target.quantity}"
    if reversal.on < target.on:
        return f"dated {reversal.on}, before transaction {target.id} on {target.on}"
    return None


_UNTIMED = datetime.min.replace(tzinfo=UTC)


def _order(event: _Applied) -> tuple[date, int, bool, datetime, int]:
    match event:
        case Split() | Bonus():
            return (event.ex_date, 0, True, _UNTIMED, event.id)
        case Acquisition():
            return (event.on, 1, event.at is None, event.at or _UNTIMED, event.id)
        case Disposal():
            return (event.on, 2, event.at is None, event.at or _UNTIMED, event.id)
        case _:
            assert_never(event)


def _apportion(quantities: list[Decimal], ratio_to: int, ratio_from: int) -> list[Decimal]:
    scale = 10**QUANTITY_PLACES
    exact = [Fraction(quantity) * ratio_to / ratio_from * scale for quantity in quantities]
    units = [floor(value) for value in exact]
    leftover = floor(sum(exact)) - sum(units)
    by_dropped_fraction = sorted(range(len(exact)), key=lambda i: (units[i] - exact[i], i))
    for i in by_dropped_fraction[:leftover]:
        units[i] += 1
    return [Decimal(unit).scaleb(-QUANTITY_PLACES) for unit in units]


def _share(total: Decimal, before: Decimal, after: Decimal, whole: Decimal) -> Decimal:
    part = Fraction(total) / Fraction(whole)
    return _round(part * Fraction(after)) - _round(part * Fraction(before))


def _round(value: Fraction, places: int = MONEY_PLACES) -> Decimal:
    return Decimal(round(value * 10**places)).scaleb(-places)


def _fits(value: Decimal, places: int) -> bool:
    return value.is_finite() and value == round(value, places)
