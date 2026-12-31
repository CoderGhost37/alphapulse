"""The estimated tax of a fund picks plan's sales, worked once on the day the plan is built and
stored with it. Nothing here sells: it shows what the planned sales would cost in tax.

Each sale is replayed in its own holding's lot book as `preview.preview` does, FIFO at the
plan's stored price, with proceeds before sale charges. Then one year view runs over every
sale together, so the yearly exemption and the loss set-off are used once across them. A sale
the preview would refuse, or one with a part whose tax cannot be estimated, is left out of the
total and counted, and the total covers only the rest: a sale left out may be a loss that
lowers the bill. With sales and none estimable, there is no total.

Waiting. For a sale with short-term lots at a gain that turn long-term within
`WAIT_WINDOW_DAYS`, the earliest such day is shown with the shares turning then. A lot at a
loss is left out: a short-term loss sets off more gains than a long-term one, so waiting never
helps it. When that day is in the same financial year and every sale is estimated, the plan's
year is worked again with that sale moved to the day and the other sales kept, at the same
price, and the difference is what waiting saves, kept only when it is a saving. Prices move.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.holdings.lots import TaxClass, origin_names, tax_class_of
from alphapulse.holdings.valuation import money
from alphapulse.ledger.rebuild import book_of
from alphapulse.lots.engine import Disposal, Origin
from alphapulse.lots.store import InstrumentHolding, first_held, stored_lots
from alphapulse.models import Account, Instrument, Transaction
from alphapulse.models.enums import PlanTaxRefusal, TaxTerm
from alphapulse.tax.preview import (
    PREVIEW_SALE,
    WAIT_WINDOW_DAYS,
    Classified,
    PreviewRefusedError,
    RealisedItem,
    YearView,
    available,
    check_book,
    check_broker,
    check_quantity,
    financial_year,
    preview_lots,
    realised_items,
    year_item,
    year_view,
)
from alphapulse.tax.profile import TaxProfile, tax_profile
from alphapulse.tax.rules import Rule, stored_rules
from alphapulse.tax.setoff import YearItem


def none_estimated_reason(count: int) -> str:
    sales = "sale has" if count == 1 else f"{count} sales have"
    return f"The plan's {sales} no tax estimate, so there is no total."


def no_lots_reason(name: str) -> str:
    return (
        f"No trades in {name} are on file, so it has no lots and its tax is not worked out. "
        "Upload the Groww trade export on Portfolio."
    )


class _LotBookRefusedError(PreviewRefusedError):
    """The holding's lots do not add up: the ledger needs fixing, not more trades."""


@dataclass(frozen=True)
class PlannedSale:
    instrument_id: int
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class SaleTax:
    # None when the sale was refused, or a part's term could not be chosen.
    short_gain: Decimal | None
    long_gain: Decimal | None
    # Why the sale's tax is not estimated, in the preview's words.
    refused: str | None
    long_term_on: date | None
    long_term_shares: Decimal | None
    # What waiting until `long_term_on` takes off the year's tax. Only above zero, and only when
    # every sale of the plan is estimated.
    wait_saves: Decimal | None
    refused_kind: PlanTaxRefusal | None = None


@dataclass(frozen=True)
class PlanTax:
    sales: dict[int, SaleTax]
    # What the estimable sales add to the year's tax together. None when the year's tax is not
    # known, with or without them, or no sale is estimable; `refused` says why.
    tax: Decimal | None
    unestimated: int
    exemption_used: Decimal | None
    refused: str | None
    # Why the profile's figures are left out, when it is for another year.
    note: str | None
    trades_through: date | None


@dataclass(frozen=True)
class _Holding:
    target: Instrument
    holding: InstrumentHolding
    tax_class: TaxClass
    names: dict[Origin, str]
    stt: dict[Origin, bool]


def _name(target: Instrument) -> str:
    return target.symbol or target.name


def _holding(session: Session, account: Account, sale: PlannedSale, on: date) -> _Holding:
    target = session.get_one(Instrument, sale.instrument_id)
    holding = InstrumentHolding(account.id, target.id)
    if first_held(session, holding) is None:
        raise PreviewRefusedError(no_lots_reason(_name(target)))
    book = book_of(session, holding)
    try:
        check_book(book)
    except PreviewRefusedError as refused:
        raise _LotBookRefusedError(str(refused)) from None
    check_broker(session, account, target, book)
    check_quantity(target, sale.quantity, available(book, on))
    stt = {origin: row.stt_paid for origin, row in stored_lots(session, holding, book).items()}
    names = origin_names(session, list(book.lots))
    return _Holding(target, holding, tax_class_of(session, target), names, stt)


def _parts(
    session: Session, found: _Holding, sale: PlannedSale, day: date, rules: Sequence[Rule]
) -> list[Classified]:
    disposal = Disposal(PREVIEW_SALE, day, sale.quantity, money(sale.quantity * sale.price))
    replayed = book_of(session, found.holding, extra=[disposal])
    lots = preview_lots(replayed, day, found.names, found.stt, found.tax_class, rules, None)
    return [lot.item for lot in lots]


def _gains(parts: Sequence[Classified]) -> tuple[Decimal | None, Decimal | None]:
    if any(part.term.term is None for part in parts):
        return None, None
    short = sum((p.gain for p in parts if p.term.term is TaxTerm.SHORT), Decimal(0))
    long = sum((p.gain for p in parts if p.term.term is TaxTerm.LONG), Decimal(0))
    return short, long


def _turning(parts: Sequence[Classified], on: date) -> tuple[date | None, Decimal | None]:
    """The first day within the window that short-term parts at a gain turn long-term, and their
    shares.
    """
    by_day: dict[date, Decimal] = {}
    for part in parts:
        turns = part.term.long_term_from
        if part.term.term is not TaxTerm.SHORT or turns is None or part.cannot_estimate:
            continue
        if part.gain <= 0:
            continue
        if 0 < (turns - on).days <= WAIT_WINDOW_DAYS:
            by_day[turns] = by_day.get(turns, Decimal(0)) + part.match.quantity
    if not by_day:
        return None, None
    first = min(by_day)
    return first, by_day[first]


def _items(name: str, parts: Sequence[Classified], profile: TaxProfile) -> list[YearItem]:
    return [year_item("sale", f"{name}: {part.origin}", part, profile) for part in parts]


def _exemption(year: YearView) -> Decimal:
    """What the sales add to the year's use of the yearly exemption."""
    with_sales = sum((line.exemption_used for line in year.with_sale.charges), Decimal(0))
    without = sum((line.exemption_used for line in year.without_sale.charges), Decimal(0))
    return with_sales - without


@dataclass(frozen=True)
class _Prepared:
    """Each sale replayed in its own lot book, before any year is worked."""

    rules: Sequence[Rule]
    profile: TaxProfile
    sells: Sequence[RealisedItem]
    results: dict[int, SaleTax]
    estimable: dict[int, tuple[_Holding, PlannedSale, list[Classified]]]


def _prepare(
    session: Session, account: Account, sales: Sequence[PlannedSale], on: date
) -> _Prepared:
    rules = stored_rules(session)
    profile, _ = tax_profile(session)
    sells: list[RealisedItem] = realised_items(session, rules, financial_year(on))

    results: dict[int, SaleTax] = {}
    estimable: dict[int, tuple[_Holding, PlannedSale, list[Classified]]] = {}
    for sale in sales:
        try:
            found = _holding(session, account, sale, on)
        except PreviewRefusedError as refused:
            refused_kind = (
                PlanTaxRefusal.LOT
                if isinstance(refused, _LotBookRefusedError)
                else PlanTaxRefusal.TRADES
            )
            results[sale.instrument_id] = SaleTax(
                None, None, str(refused), None, None, None, refused_kind
            )
            continue
        parts = _parts(session, found, sale, on, rules)
        short, long = _gains(parts)
        turns_on, turning = _turning(parts, on)
        reason = next((p.cannot_estimate for p in parts if p.cannot_estimate), None)
        kind = None if reason is None else PlanTaxRefusal.LOT
        results[sale.instrument_id] = SaleTax(short, long, reason, turns_on, turning, None, kind)
        if reason is None:
            estimable[sale.instrument_id] = (found, sale, parts)
    return _Prepared(rules, profile, sells, results, estimable)


@dataclass(frozen=True)
class AloneTax:
    """What one sale adds to the year's tax with no other sale; `refused` says why it is None."""

    tax: Decimal | None
    refused: str | None


@dataclass(frozen=True)
class SellAllTax:
    alone: dict[int, AloneTax]
    # The estimable sales worked together, so the yearly exemption is used once.
    together: AloneTax
    unestimated: int
    # Why the profile's figures are left out, when it is for another year.
    note: str | None


def sell_all_tax(
    session: Session, account: Account, sales: Sequence[PlannedSale], on: date
) -> SellAllTax:
    """The tax of each of `sales` on its own, and of all of them together, from one replay of
    each lot book.
    """
    ready = _prepare(session, account, sales, on)
    items = {
        instrument_id: _items(_name(found.target), parts, ready.profile)
        for instrument_id, (found, _, parts) in ready.estimable.items()
    }

    def worked(sold: Sequence[YearItem]) -> tuple[AloneTax, str | None]:
        view = year_view(ready.profile, ready.rules, on, ready.sells, sold)
        tax = view.sale_tax
        return AloneTax(
            tax, None if tax is not None else view.cannot_estimate[0]
        ), view.profile_note

    alone = {
        instrument_id: worked(items[instrument_id])[0]
        if instrument_id in items
        else AloneTax(None, result.refused)
        for instrument_id, result in ready.results.items()
    }
    together, note = worked([item for sold in items.values() for item in sold])
    if not items:
        together = AloneTax(None, "No sale has a tax estimate, so there is no total.")
    return SellAllTax(alone, together, len(sales) - len(items), note)


def plan_tax(session: Session, account: Account, sales: Sequence[PlannedSale], on: date) -> PlanTax:
    """The tax of selling each of `sales` from `account` on `on`, worked together."""
    ready = _prepare(session, account, sales, on)
    rules, profile, sells = ready.rules, ready.profile, ready.sells
    results, estimable = ready.results, ready.estimable
    year = financial_year(on)

    def worked(moved: int | None = None, to: date | None = None) -> YearView:
        items: list[YearItem] = []
        for instrument_id, (found, sale, parts) in estimable.items():
            if instrument_id == moved and to is not None:
                parts = _parts(session, found, sale, to, rules)
            items += _items(_name(found.target), parts, profile)
        return year_view(profile, rules, on, sells, items)

    trades_through = session.scalar(
        select(func.max(Transaction.trade_date)).where(Transaction.account_id == account.id)
    )
    unestimated = sum(1 for result in results.values() if result.refused is not None)
    now = worked()
    if sales and not estimable:
        return PlanTax(
            sales=results,
            tax=None,
            unestimated=unestimated,
            exemption_used=None,
            refused=none_estimated_reason(unestimated),
            note=now.profile_note,
            trades_through=trades_through,
        )

    tax = now.sale_tax
    if tax is not None and unestimated == 0:
        for instrument_id in estimable:
            result = results[instrument_id]
            turns_on = result.long_term_on
            if turns_on is None or financial_year(turns_on) != year:
                continue
            then = worked(instrument_id, turns_on).sale_tax
            if then is not None and tax - then > 0:
                results[instrument_id] = SaleTax(
                    result.short_gain,
                    result.long_gain,
                    None,
                    turns_on,
                    result.long_term_shares,
                    tax - then,
                )

    return PlanTax(
        sales=results,
        tax=tax,
        unestimated=unestimated,
        exemption_used=None if tax is None else _exemption(now),
        refused=None if tax is not None else now.cannot_estimate[0],
        note=now.profile_note,
        trades_through=trades_through,
    )
