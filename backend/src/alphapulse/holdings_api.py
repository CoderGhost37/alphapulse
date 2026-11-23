"""What the Holdings screen reads: every holding at the end of the day by account and in
total, each Groww holding's reconciliation and those with no lots yet, and one holding's open
lots and realised matches with their tax terms.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from alphapulse.clock import IST
from alphapulse.holdings.broker import Check, Reconciliation
from alphapulse.holdings.day_change import DayChange, DayChangeTotal, day_changes, total
from alphapulse.holdings.lots import OpenLot, RealisedMatch, Term, lot_sheet
from alphapulse.holdings.valuation import (
    HoldingValue,
    Price,
    PriceKind,
    Totals,
    WithoutLots,
    Xirr,
    money,
    portfolio,
)
from alphapulse.http_body import problems
from alphapulse.ledger.rebuild import lock_months
from alphapulse.lots.store import InstrumentHolding, SchemeHolding, holdings
from alphapulse.models import Account, Instrument, Scheme, SchemeTaxClassification
from alphapulse.models.enums import AccountKind, SchemeTaxClass, TaxTerm
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, Now
from alphapulse.tax.rules import stored_rules

router = APIRouter(prefix="/api/holdings", tags=["holdings"])


class HoldingAccountOut(BaseModel):
    id: int
    kind: AccountKind
    institution: str
    number: str


class HoldingPriceOut(BaseModel):
    kind: PriceKind = Field(description="A stored daily close, or an AMFI NAV.")
    value: Exact
    day: date = Field(description="The session of the close, or the NAV date.")
    stale: str | None = Field(description="Why the price is more than 7 days old. Null if not.")


class XirrFlowOut(BaseModel):
    on: date
    amount: Exact = Field(description="Negative for money put in, positive for money out.")
    what: str


class XirrOut(BaseModel):
    percent: Exact | None = Field(description="Annual rate in percent, 4 places.")
    reason: str | None = Field(description="Why there is no rate.")
    flows: list[XirrFlowOut] = Field(description="Every flow the rate solves, oldest first.")
    npv_residual: Exact | None = Field(description="The flows discounted at the rate.")


class DayChangeOut(BaseModel):
    previous: Exact = Field(description="The stored close or NAV before the latest one.")
    previous_day: date
    amount: Exact = Field(
        description="Quantity times the latest price less the previous, 4 places."
    )
    percent: Exact | None = Field(description="The price's change against the previous one.")


class ReconciliationOut(BaseModel):
    status: Reconciliation = Field(
        description="`reconciled` when the open lots hold Groww's quantity, `unreconciled` when "
        "they do not, and `no_lots` when the Groww demat has no transaction in it yet."
    )
    broker_quantity: Exact = Field(
        description="Groww's quantity at its latest sync, 0 when Groww no longer lists it."
    )
    lots_quantity: Exact | None = Field(
        description="What the open lots held on the sync's date. Null with no lots."
    )
    as_of: date = Field(description="The IST date of Groww's latest sync.")


class HoldingOut(BaseModel):
    key: str = Field(description="The ISIN, or the AMFI code: the lots route's target.")
    isin: str | None
    amfi_code: int | None
    symbol: str | None
    name: str
    asset_class: str = Field(
        description="`equity`, `gold` or `silver` for a share or ETF; a scheme's tax class, or "
        "`unclassified`."
    )
    quantity: Exact
    cost: Exact = Field(description="What the open lots still carry of their cost.")
    fees: Exact = Field(description="What the open lots still carry of their buying fees.")
    invested: Exact = Field(description="Cost plus fees.")
    price: HoldingPriceOut | None
    missing_price: str | None = Field(description="Why there is no price, when something is held.")
    value: Exact | None = Field(description="Quantity times price, rounded to 4 places.")
    gain: Exact | None = Field(description="Value less invested.")
    gain_percent: Exact | None = Field(description="Gain as a percent of invested.")
    weight: Exact | None = Field(description="Percent of the total value of priced holdings.")
    realised_gain: Exact = Field(description="Proceeds less fees and cost over every sell.")
    income: Exact = Field(description="Gross dividends and IDCW payouts received, before TDS.")
    income_tds: Exact = Field(description="TDS deducted from those payouts.")
    payouts: int = Field(description="Dividends and IDCW payouts entered for the holding.")
    open_lots: int
    xirr: XirrOut
    issues: list[str] = Field(description="Why the holding's ledger does not add up, in words.")
    day_change: DayChangeOut | None = Field(
        description="The latest price against the one before. Null when nothing is held, or "
        "see day_change_missing."
    )
    day_change_missing: str | None = Field(description="Why a held position has no day change.")
    class_confirmed: bool | None = Field(
        description="For a scheme, whether its tax class is settled, by Kushagra's override or "
        "by a SEBI category that settles it; the sell preview estimates only a settled class. "
        "Null for a share or ETF."
    )
    pending_actions: list[str] = Field(
        description="Splits and bonuses Upstox lists that are not entered, which make the "
        "value wrong until confirmed."
    )
    reconciliation: ReconciliationOut | None = Field(
        description="The lots against Groww's latest sync, for a share or ETF in the Groww "
        "demat. A sell preview is off while it is unreconciled. Null elsewhere."
    )


class WithoutLotsOut(BaseModel):
    """A holding Groww lists with no transaction in the Groww demat: its lots wait for the
    Groww trade export, so it has no cost, gain or tax preview.
    """

    key: str = Field(description="The ISIN.")
    isin: str
    symbol: str | None
    name: str
    asset_class: str = Field(description="`equity`, `gold` or `silver`.")
    quantity: Exact = Field(description="Groww's quantity, T1 and locked units included.")
    average_price: Exact | None = Field(
        description="Groww's average buying price, as Groww states it. Not a tax cost."
    )
    price: HoldingPriceOut | None
    missing_price: str | None = Field(description="Why there is no price, when something is held.")
    value: Exact | None = Field(description="Groww's quantity times the price, 4 places.")
    reconciliation: ReconciliationOut


class HoldingTotalsOut(BaseModel):
    invested: Exact = Field(description="Invested cost of every holding with units.")
    value: Exact | None = Field(description="Value of the priced holdings.")
    priced_invested: Exact = Field(description="Invested cost of the priced holdings.")
    gain: Exact | None = Field(description="Value less the priced holdings' invested cost.")
    gain_percent: Exact | None
    unpriced: int = Field(description="Holdings with units and no price, left out of value.")
    xirr: XirrOut
    day_change: Exact | None = Field(description="The day change of the holdings that have one.")
    day_change_percent: Exact | None = Field(
        description="The day change as a percent of those holdings' value at the previous price."
    )
    day_change_counted: int = Field(description="Held positions in the day change.")
    day_change_left_out: int = Field(
        description="Held positions with no day change: no price, a stale one, or none before it."
    )
    income: Exact = Field(description="Gross dividends and IDCW payouts of every holding.")
    income_tds: Exact
    without_lots: int = Field(description="Groww holdings with no lots, left out of every figure.")
    without_lots_value: Exact = Field(
        description="The value of the priced Groww holdings with no lots, at Groww's quantity."
    )
    without_lots_unpriced: int = Field(description="Groww holdings with no lots and no price.")


class AccountHoldingsOut(BaseModel):
    account: HoldingAccountOut
    holdings: list[HoldingOut] = Field(description="Held first, then sold out, by name.")
    without_lots: list[WithoutLotsOut] = Field(
        description="Groww's holdings in this demat with no transaction yet, by name."
    )
    totals: HoldingTotalsOut


class HoldingsOut(BaseModel):
    as_of: date = Field(description="Today in IST. Prices are the latest stored up to it.")
    accounts: list[AccountHoldingsOut]
    totals: HoldingTotalsOut


class LotTermOut(BaseModel):
    term: TaxTerm | None = Field(description="Null when no rule can be chosen; see reason.")
    rule_code: str | None
    long_term_from: date | None = Field(description="The first sale date that is long-term.")
    reason: str | None = Field(description="Why there is no term, such as a rule needing review.")
    recheck_due: bool


class OpenLotOut(BaseModel):
    origin: str
    acquired_on: date = Field(description="The date the holding period counts from.")
    available_from: date = Field(
        description="The first date the units existed to sell. Later than `acquired_on` only "
        "for shares allotted in a demerger, which keep the parent lot's date."
    )
    original_quantity: Exact
    remaining_quantity: Exact
    unit_cost: Exact = Field(description="The lot's cost over its original quantity, 8 places.")
    remaining_cost: Exact
    remaining_fees: Exact
    stt_paid: bool
    locked_until: date | None = Field(description="An ELSS lot cannot be redeemed before this.")
    months_held: int = Field(description="Whole calendar months held to today.")
    days_held: int
    term: LotTermOut = Field(description="Short or long term for a sale today.")
    days_to_long_term: int | None = Field(description="0 once long-term; null with no term.")


class RealisedMatchOut(BaseModel):
    sale_transaction_id: int
    origin: str
    acquired_on: date
    sold_on: date
    quantity: Exact
    proceeds: Exact
    sale_fees: Exact
    cost: Exact
    acquisition_fees: Exact
    gain: Exact = Field(description="Proceeds less sale fees, cost and buying fees.")
    term: LotTermOut = Field(description="The term on the sale date.")


class AccountLotsOut(BaseModel):
    account: HoldingAccountOut
    open_lots: list[OpenLotOut]
    matches: list[RealisedMatchOut]
    issues: list[str]
    lock_in_months: int | None


class HoldingLotsOut(BaseModel):
    key: str
    isin: str | None
    amfi_code: int | None
    symbol: str | None
    name: str
    tax_asset_class: str | None = Field(description="The class the tax rules are chosen for.")
    tax_class_reason: str | None = Field(description="Why there is no tax class.")
    as_of: date
    accounts: list[AccountLotsOut]


def _account(row: Account) -> HoldingAccountOut:
    return HoldingAccountOut(
        id=row.id, kind=row.kind, institution=row.institution, number=row.number
    )


def _price(price: Price | None) -> HoldingPriceOut | None:
    if price is None:
        return None
    return HoldingPriceOut(kind=price.kind, value=price.value, day=price.day, stale=price.stale)


def _xirr(figure: Xirr) -> XirrOut:
    return XirrOut(
        percent=figure.percent,
        reason=figure.reason,
        flows=[XirrFlowOut(on=f.on, amount=f.amount, what=f.what) for f in figure.flows],
        npv_residual=figure.npv_residual,
    )


def _totals(totals: Totals, day: DayChangeTotal, unlotted: list[WithoutLots]) -> HoldingTotalsOut:
    priced = [row.value for row in unlotted if row.value is not None]
    return HoldingTotalsOut(
        invested=totals.invested,
        value=totals.value,
        priced_invested=totals.priced_invested,
        gain=totals.gain,
        gain_percent=totals.gain_percent,
        unpriced=totals.unpriced,
        xirr=_xirr(totals.xirr),
        day_change=day.amount,
        day_change_percent=day.percent,
        day_change_counted=day.counted,
        day_change_left_out=day.left_out,
        income=totals.income,
        income_tds=totals.income_tds,
        without_lots=len(unlotted),
        without_lots_value=money(sum(priced, Decimal(0))),
        without_lots_unpriced=len(unlotted) - len(priced),
    )


def _reconciliation(found: Check, as_of: date) -> ReconciliationOut:
    return ReconciliationOut(
        status=found.status,
        broker_quantity=found.reported.normalize(),
        lots_quantity=None if found.held is None else found.held.normalize(),
        as_of=as_of,
    )


def _without_lots(row: WithoutLots, as_of: date) -> WithoutLotsOut:
    return WithoutLotsOut(
        key=row.target.isin,
        isin=row.target.isin,
        symbol=row.target.symbol,
        name=row.target.name,
        asset_class=row.target.asset_class.value,
        quantity=row.quantity.normalize(),
        average_price=row.average_price,
        price=_price(row.price),
        missing_price=row.missing_price,
        value=row.value,
        reconciliation=_reconciliation(row.reconciliation, as_of),
    )


def _day_change(change: DayChange | str | None) -> DayChangeOut | None:
    if not isinstance(change, DayChange):
        return None
    return DayChangeOut(
        previous=change.previous,
        previous_day=change.previous_day,
        amount=change.amount,
        percent=change.percent,
    )


def _holding(
    row: HoldingValue, change: DayChange | str | None, settled: set[int], synced: date | None
) -> HoldingOut:
    target = row.target
    is_share = isinstance(target, Instrument)
    return HoldingOut(
        key=row.key,
        isin=target.isin if isinstance(target, Instrument) else None,
        amfi_code=target.amfi_code if isinstance(target, Scheme) else None,
        symbol=target.symbol if isinstance(target, Instrument) else None,
        name=target.name,
        asset_class=row.asset_class,
        quantity=row.quantity.normalize() if is_share else row.quantity,
        cost=row.cost,
        fees=row.fees,
        invested=row.invested,
        price=_price(row.price),
        missing_price=row.missing_price,
        value=row.value,
        gain=row.gain,
        gain_percent=row.gain_percent,
        weight=row.weight,
        realised_gain=row.realised_gain,
        income=row.income,
        income_tds=row.income_tds,
        payouts=row.payouts,
        open_lots=sum(1 for lot in row.book.lots if lot.remaining_quantity > 0),
        xirr=_xirr(row.xirr),
        issues=list(row.issues),
        day_change=_day_change(change),
        day_change_missing=change if isinstance(change, str) else None,
        class_confirmed=None if is_share else target.id in settled,
        pending_actions=list(row.pending_actions),
        reconciliation=None
        if row.reconciliation is None or synced is None
        else _reconciliation(row.reconciliation, synced),
    )


@router.get("")
def get_holdings(db: Db, now: Now) -> HoldingsOut:
    """Every holding with a transaction, by account and in total, valued at the latest stored
    close or NAV up to today, with its unrealised gain, weight and XIRR, each with its working,
    and Groww's holdings with no lots yet.
    """
    book = portfolio(db, now)
    rows = [row for group in book.accounts for row in group.holdings]
    changes = day_changes(db, rows)
    settled = set(
        db.scalars(
            select(SchemeTaxClassification.scheme_id).where(
                SchemeTaxClassification.scheme_id.in_(
                    [row.target.id for row in rows if isinstance(row.target, Scheme)]
                ),
                func.coalesce(
                    SchemeTaxClassification.override_class, SchemeTaxClassification.derived_class
                )
                != SchemeTaxClass.NEEDS_REVIEW,
            )
        )
    )
    synced = book.broker.as_of if book.broker else None
    return HoldingsOut(
        as_of=book.as_of,
        accounts=[
            AccountHoldingsOut(
                account=_account(group.account),
                holdings=[
                    _holding(row, changes.get(id(row)), settled, synced) for row in group.holdings
                ],
                without_lots=[
                    _without_lots(row, synced) for row in group.without_lots if synced is not None
                ],
                totals=_totals(group.totals, total(group.holdings, changes), group.without_lots),
            )
            for group in book.accounts
        ],
        totals=_totals(book.totals, total(rows, changes), book.without_lots),
    )


def _term(term: Term) -> LotTermOut:
    return LotTermOut(
        term=term.term,
        rule_code=term.rule_code,
        long_term_from=term.long_term_from,
        reason=term.reason,
        recheck_due=term.recheck_due,
    )


def _units(quantity: Decimal, whole: bool) -> Decimal:
    """Shares and ETF units are whole, so they leave without the scale's six zeros."""
    return quantity.normalize() if whole else quantity


def _open_lot(item: OpenLot, whole: bool) -> OpenLotOut:
    lot = item.lot
    return OpenLotOut(
        origin=item.origin,
        acquired_on=lot.acquired_on,
        available_from=lot.available_from,
        original_quantity=_units(lot.original_quantity, whole),
        remaining_quantity=_units(lot.remaining_quantity, whole),
        unit_cost=lot.unit_cost,
        remaining_cost=lot.remaining_cost,
        remaining_fees=lot.remaining_fees,
        stt_paid=item.stt_paid,
        locked_until=lot.locked_until,
        months_held=item.months_held,
        days_held=item.days_held,
        term=_term(item.term),
        days_to_long_term=item.days_to_long_term,
    )


def _match(item: RealisedMatch, whole: bool) -> RealisedMatchOut:
    match = item.match
    return RealisedMatchOut(
        sale_transaction_id=match.sale,
        origin=item.origin,
        acquired_on=match.acquired_on,
        sold_on=match.sold_on,
        quantity=_units(match.quantity, whole),
        proceeds=match.proceeds,
        sale_fees=match.sale_fees,
        cost=match.cost,
        acquisition_fees=match.acquisition_fees,
        gain=item.gain,
        term=_term(item.term),
    )


@router.get("/{target}/lots", responses=problems(404))
def get_lots(
    target: str, db: Db, now: Now, account_id: Annotated[int | None, Query()] = None
) -> HoldingLotsOut:
    """One holding's open lots and realised matches in each account that holds it, or in one
    account. `target` is an ISIN or an AMFI code. Each lot's term is for a sale today under the
    stored tax rules, and a rule that needs review is shown as such, without a term.
    """
    found: Instrument | Scheme | None
    if target.isdigit():
        found = db.scalars(select(Scheme).where(Scheme.amfi_code == int(target))).one_or_none()
    else:
        found = db.scalars(select(Instrument).where(Instrument.isin == target)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument or scheme is {target}.")
    is_share = isinstance(found, Instrument)
    wanted = [
        holding
        for holding in holdings(db)
        if (account_id is None or holding.account_id == account_id)
        and (
            (
                isinstance(holding, InstrumentHolding)
                and is_share
                and holding.instrument_id == found.id
            )
            or (
                isinstance(holding, SchemeHolding)
                and not is_share
                and holding.scheme_id == found.id
            )
        )
    ]
    if not wanted:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No account holds {target}"
            + ("." if account_id is None else f" in account {account_id}."),
        )
    today = now.astimezone(IST).date()
    rules = stored_rules(db)
    sheets = []
    tax_class = None
    for holding in wanted:
        sheet = lot_sheet(db, holding, found, rules, today)
        tax_class = sheet.tax_class
        sheets.append(
            AccountLotsOut(
                account=_account(db.get_one(Account, holding.account_id)),
                open_lots=[_open_lot(item, is_share) for item in sheet.open_lots],
                matches=[_match(item, is_share) for item in sheet.matches],
                issues=sheet.issues,
                lock_in_months=lock_months(db, holding),
            )
        )
    return HoldingLotsOut(
        key=target,
        isin=found.isin if isinstance(found, Instrument) else None,
        amfi_code=found.amfi_code if isinstance(found, Scheme) else None,
        symbol=found.symbol if isinstance(found, Instrument) else None,
        name=found.name,
        tax_asset_class=None
        if tax_class is None or tax_class.asset_class is None
        else tax_class.asset_class.value,
        tax_class_reason=None if tax_class is None else tax_class.reason,
        as_of=today,
        accounts=sheets,
    )
