"""A holding's open lots and realised matches, each with its tax term under the stored rules.

Term. A lot's term today is what `tax.choice.choose_rule` gives for a sale today, from the
holding's tax asset class and the lot's acquisition date. When it refuses, because a rule
needs review, no rule covers the dates or the class is not settled, the lot says so and has no
term. A realised match's term is the rule's for its own sale date.

Tax asset class. A gold or silver ETF is `gold_silver_etf`. Any other instrument is a listed
equity share, except a REIT or InvIT unit, which no rule covers yet. A scheme takes its tax
class, Kushagra's override first.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.ledger.rebuild import book_of, day_text, describe
from alphapulse.lots.engine import FromAction, FromTransaction, Lot, Match, Origin
from alphapulse.lots.periods import months_held
from alphapulse.lots.store import Holding, stored_lots
from alphapulse.models import (
    CorporateAction,
    Instrument,
    Scheme,
    SchemeTaxClassification,
    Transaction,
    UpstoxInstrument,
)
from alphapulse.models.enums import (
    AssetClass,
    CorporateActionType,
    SchemeTaxClass,
    TaxAssetClass,
    TaxTerm,
    UpstoxSegment,
)
from alphapulse.tax.choice import NoRuleError, choose_rule
from alphapulse.tax.rules import Rule

TRUST_SERIES = frozenset({"RR", "IV"})


@dataclass(frozen=True)
class TaxClass:
    asset_class: TaxAssetClass | None
    # Why there is no asset class to choose a rule for.
    reason: str | None


@dataclass(frozen=True)
class Term:
    term: TaxTerm | None
    rule_code: str | None
    long_term_from: date | None
    reason: str | None
    recheck_due: bool = False


@dataclass(frozen=True)
class OpenLot:
    lot: Lot
    origin: str
    stt_paid: bool
    months_held: int
    days_held: int
    term: Term
    days_to_long_term: int | None


@dataclass(frozen=True)
class RealisedMatch:
    match: Match
    origin: str
    gain: Decimal
    term: Term


@dataclass(frozen=True)
class LotSheet:
    tax_class: TaxClass
    open_lots: list[OpenLot]
    matches: list[RealisedMatch]
    issues: list[str]


def tax_class_of(session: Session, target: Instrument | Scheme) -> TaxClass:
    if isinstance(target, Instrument):
        if target.asset_class in (AssetClass.GOLD, AssetClass.SILVER):
            return TaxClass(TaxAssetClass.GOLD_SILVER_ETF, None)
        series = session.scalar(
            select(UpstoxInstrument.series).where(
                UpstoxInstrument.isin == target.isin,
                UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
            )
        )
        if series in TRUST_SERIES:
            return TaxClass(None, "A REIT or InvIT unit: no stored tax rule covers its class yet.")
        return TaxClass(TaxAssetClass.LISTED_EQUITY_SHARE, None)
    row = session.get(SchemeTaxClassification, target.id)
    if row is None:
        return TaxClass(None, "The scheme has no tax class yet. AMFI's NAV job classifies it.")
    effective = row.override_class or row.derived_class
    if effective is SchemeTaxClass.NEEDS_REVIEW:
        return TaxClass(None, f"The scheme's tax class needs review: {row.derived_reason}")
    return TaxClass(TaxAssetClass(effective.value), None)


def term_of(rules: list[Rule], tax_class: TaxClass, acquired_on: date, sold_on: date) -> Term:
    if tax_class.asset_class is None:
        return Term(None, None, None, tax_class.reason)
    try:
        choice = choose_rule(rules, tax_class.asset_class, acquired_on, sold_on)
    except NoRuleError as error:
        return Term(None, None, None, f"{str(error)[:1].upper()}{str(error)[1:]}.")
    return Term(choice.term, choice.rule.code, choice.long_term_from, None, choice.recheck_due)


def origin_names(session: Session, book_lots: list[Lot]) -> dict[Origin, str]:
    transaction_ids = [
        lot.origin.transaction for lot in book_lots if isinstance(lot.origin, FromTransaction)
    ]
    trades = {
        row.id: row
        for row in session.scalars(select(Transaction).where(Transaction.id.in_(transaction_ids)))
    }
    action_ids = {lot.origin.action for lot in book_lots if isinstance(lot.origin, FromAction)}
    actions = {
        row.id: row
        for row in session.scalars(
            select(CorporateAction).where(CorporateAction.id.in_(action_ids))
        )
    }
    names: dict[Origin, str] = {}
    for lot in book_lots:
        match lot.origin:
            case FromTransaction(transaction):
                trade = trades[transaction]
                kind = trade.type.value.replace("_", " ")
                names[lot.origin] = (
                    f"{kind.capitalize()} on {day_text(trade.trade_date)} (transaction {trade.id})"
                )
            case FromAction(action, parent):
                row = actions[action]
                verb = "Split" if row.type is CorporateActionType.SPLIT else "Bonus"
                parent_name = names[parent]
                names[lot.origin] = (
                    f"{verb} {row.ratio_from}:{row.ratio_to} on {day_text(row.ex_date)}, from "
                    f"{parent_name[:1].lower()}{parent_name[1:]}"
                )
    return names


def lot_sheet(
    session: Session,
    holding: Holding,
    target: Instrument | Scheme,
    rules: list[Rule],
    today: date,
) -> LotSheet:
    book = book_of(session, holding)
    tax_class = tax_class_of(session, target)
    names = origin_names(session, list(book.lots))
    rows = stored_lots(session, holding, book)
    open_lots = []
    for lot in book.lots:
        if lot.remaining_quantity == 0 or lot.acquired_on > today:
            continue
        term = term_of(rules, tax_class, lot.acquired_on, today)
        days_to_long = None
        if term.long_term_from is not None:
            days_to_long = max(0, (term.long_term_from - today).days)
        row = rows.get(lot.origin)
        open_lots.append(
            OpenLot(
                lot=lot,
                origin=names[lot.origin],
                stt_paid=row is not None and row.stt_paid,
                months_held=months_held(lot.acquired_on, today),
                days_held=(today - lot.acquired_on).days,
                term=term,
                days_to_long_term=days_to_long,
            )
        )
    matches = [
        RealisedMatch(
            match=match,
            origin=names[match.lot],
            gain=match.proceeds - match.sale_fees - match.cost - match.acquisition_fees,
            term=term_of(rules, tax_class, match.acquired_on, match.sold_on),
        )
        for match in book.matches
    ]
    return LotSheet(
        tax_class=tax_class,
        open_lots=sorted(open_lots, key=lambda item: item.lot.acquired_on),
        matches=sorted(matches, key=lambda item: (item.match.sold_on, item.match.acquired_on)),
        issues=[describe(issue, book) for issue in book.issues],
    )
