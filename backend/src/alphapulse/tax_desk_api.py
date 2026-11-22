"""What the Tax lot desk reads: the sell preview and the realised gains of a financial year.

Both are worked out when asked and change nothing. The preview is a POST only because its
input is a structured body with exact decimals as text; it writes nothing.
"""

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from alphapulse.clock import IST
from alphapulse.exit_loads_api import ScheduleOut, schedule_out
from alphapulse.holdings.lots import Term
from alphapulse.holdings_api import HoldingAccountOut, LotTermOut
from alphapulse.http_body import problems
from alphapulse.ledger.rebuild import day_text
from alphapulse.models import Account, Instrument, Scheme
from alphapulse.models.enums import AccountKind, TaxAssetClass, TaxRuleStatus, TaxTerm
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.tax import exit_loads
from alphapulse.tax.estimate import Estimate
from alphapulse.tax.preview import (
    WAIT_WINDOW_DAYS,
    Classified,
    ExemptionUsed,
    LotLoad,
    PreviewNotFoundError,
    PreviewRefusedError,
    RealisedItem,
    RealisedYear,
    YearView,
    financial_year,
    preview,
    realised_year,
    realised_years,
)
from alphapulse.tax.profile import TaxProfile
from alphapulse.tax.setoff import SET_OFF_RULES, Charge, Loss, YearItem, YearTax
from alphapulse.tax_api import Exact as Percent
from alphapulse.tax_api import SourceOut, TaxRuleOut

router = APIRouter(prefix="/api/tax", tags=["tax"])

DISCLAIMER = (
    "An estimate from the stored, verified rules and your tax profile, not tax advice. "
    "Confirm with a chartered accountant before you act."
)
PRICE_NOTE = "The price is held constant; prices move."


class PreviewIn(BaseModel):
    account_id: int
    target: str = Field(min_length=1, max_length=20, description="An ISIN or an AMFI code.")
    quantity: str = Field(description="Units to sell, as text: whole units for shares and ETFs.")
    sale_date: date | None = Field(
        default=None, description="Today in IST when left out; a later date is a what-if."
    )
    price: str | None = Field(
        default=None,
        description="Price per unit as text. The latest stored close or NAV when null.",
    )


def _term(term: Term) -> LotTermOut:
    return LotTermOut(
        term=term.term,
        rule_code=term.rule_code,
        long_term_from=term.long_term_from,
        reason=term.reason,
        recheck_due=term.recheck_due,
    )


TaxState = Literal["estimated", "cannot_estimate", "locked"]


class SoldPartOut(BaseModel):
    origin: str = Field(description="The lot, in words: its buy, or the action that made it.")
    acquired_on: date
    sold_on: date
    quantity: Exact
    proceeds: Exact = Field(description="This lot's share of the proceeds, cumulative rounding.")
    sale_fees: Exact
    cost: Exact = Field(description="This lot's share of its cost, cumulative rounding.")
    acquisition_fees: Exact
    exit_load: Exact = Field(
        description="The exit load on this part, which comes off the consideration received."
    )
    gain: Exact = Field(description="Proceeds less sale fees, exit load, cost and buying fees.")
    stt_paid: bool = Field(description="STT was paid on the lot's purchase.")
    term: LotTermOut
    tax: TaxState = Field(description="Whether this part's tax is in the estimate.")
    cannot_estimate: str | None = Field(description="Why its tax cannot be estimated.")


def _part(item: Classified, whole: bool, locked: bool = False) -> dict[str, object]:
    m = item.match
    state: TaxState = (
        "locked" if locked else "cannot_estimate" if item.cannot_estimate else "estimated"
    )
    return {
        "origin": item.origin,
        "acquired_on": m.acquired_on,
        "sold_on": m.sold_on,
        "quantity": m.quantity.normalize() if whole else m.quantity,
        "proceeds": m.proceeds,
        "sale_fees": m.sale_fees,
        "cost": m.cost,
        "acquisition_fees": m.acquisition_fees,
        "exit_load": item.exit_load,
        "gain": item.gain,
        "stt_paid": item.stt_paid,
        "term": _term(item.term),
        "tax": state,
        "cannot_estimate": item.cannot_estimate,
    }


class LotLoadOut(BaseModel):
    percent: Exact = Field(description="The tier's load on the sale date; 0 past the last tier.")
    tier_within: int | None = Field(description="The tier's period; null past the last tier.")
    tier_ends_on: date | None = Field(description="The last redemption date in the tier.")
    amount: Exact = Field(description="Percent of this part's proceeds, half to even, 4 places.")
    changes_on: date | None = Field(description="The first day of the next tier, or nil load.")
    days_to_change: int | None
    next_percent: Exact | None
    next_amount: Exact | None = Field(description="The load from that day, at the same price.")


def _lot_load(load: LotLoad | None) -> LotLoadOut | None:
    if load is None:
        return None
    found = load.applied
    return LotLoadOut(
        percent=found.percent,
        tier_within=None if found.tier is None else found.tier.within,
        tier_ends_on=found.ends_on,
        amount=load.amount,
        changes_on=found.changes_on,
        days_to_change=load.days_to_change,
        next_percent=found.next_percent,
        next_amount=load.next_amount,
    )


class PreviewLotOut(SoldPartOut):
    months_held: int = Field(description="Whole calendar months held on the sale date.")
    days_held: int
    days_to_long_term: int | None = Field(description="From the sale date; 0 once long-term.")
    locked_until: date | None = Field(description="An ELSS lot cannot be redeemed before this.")
    locked: bool = Field(description="Locked on the sale date, so it cannot be sold.")
    load: LotLoadOut | None = Field(description="Null when no exit load schedule applies.")


class ExemptionOut(BaseModel):
    amount: Exact = Field(description="The rule's yearly exemption.")
    used_before: Exact = Field(description="Used earlier in the year, and by earlier rules here.")
    available: Exact
    used: Exact


class BucketOut(BaseModel):
    rule: TaxRuleOut = Field(description="The stored rule, with its sources and verified date.")
    parts: int = Field(description="Sold parts of lots taxed under the rule.")
    net_gain: Exact = Field(description="Gains less losses under the rule.")
    exemption: ExemptionOut | None
    taxable: Exact = Field(description="The net gain, never below 0, less the exemption used.")
    rate_percent: Percent
    rate_from: Literal["rule", "slab"] = Field(
        description="`rule` when the rule states the percent, `slab` for the profile's slab."
    )
    tax: Exact = Field(description="Taxable times the rate, half to even to 4 places.")


class TaxEstimateOut(BaseModel):
    buckets: list[BucketOut]
    cannot_estimate: list[str] = Field(description="Why some gains cannot be estimated.")
    complete: bool
    tax: Exact = Field(description="Before surcharge and cess, over the estimated parts.")
    surcharge_percent: Percent
    surcharge: Exact
    cess_percent: Percent
    cess: Exact
    covered_total: Exact = Field(description="Tax, surcharge and cess of the estimated parts.")
    total: Exact | None = Field(description="Null while any part cannot be estimated.")


def _estimate(figures: Estimate) -> TaxEstimateOut:
    return TaxEstimateOut(
        buckets=[
            BucketOut(
                rule=TaxRuleOut.of(bucket.rule),
                parts=bucket.count,
                net_gain=bucket.net_gain,
                exemption=None
                if bucket.exemption is None
                else ExemptionOut(
                    amount=bucket.exemption.amount,
                    used_before=bucket.exemption.used_before,
                    available=bucket.exemption.available,
                    used=bucket.exemption.used,
                ),
                taxable=bucket.taxable,
                rate_percent=bucket.rate_percent,
                rate_from="rule" if bucket.rate_from == "rule" else "slab",
                tax=bucket.tax,
            )
            for bucket in figures.buckets
        ],
        cannot_estimate=list(figures.cannot_estimate),
        complete=figures.complete,
        tax=figures.tax,
        surcharge_percent=figures.surcharge_percent,
        surcharge=figures.surcharge,
        cess_percent=figures.cess_percent,
        cess=figures.cess,
        covered_total=figures.total,
        total=figures.total if figures.complete else None,
    )


class ExemptionUsedOut(BaseModel):
    financial_year: int = Field(description="2026 is FY 2026-27.")
    from_profile: Exact = Field(description="The profile's realised 112A gains, if for this year.")
    profile_note: str | None
    from_sells: Exact = Field(description="Net 112A gains of stored sells this year.")
    sells: int
    used: Exact = Field(description="From the profile plus from sells, never below 0.")
    unknown: str | None = Field(description="Why what was used is not known.")


def _used(used: ExemptionUsed) -> ExemptionUsedOut:
    return ExemptionUsedOut(
        financial_year=used.financial_year,
        from_profile=used.from_profile,
        profile_note=used.profile_note,
        from_sells=used.from_sells,
        sells=used.sells,
        used=used.used,
        unknown=used.unknown,
    )


class ChargeOut(BaseModel):
    term: TaxTerm
    rate_percent: Percent
    rate_from: Literal["rule", "slab"]
    exemption: Exact | None = Field(description="The yearly 112A exemption this charge shares.")
    section: str


def _charge(charge: Charge) -> ChargeOut:
    return ChargeOut(
        term=charge.term,
        rate_percent=charge.rate_percent,
        rate_from="rule" if charge.rate_from == "rule" else "slab",
        exemption=charge.exemption,
        section=charge.section,
    )


class YearItemOut(BaseModel):
    source: Literal["sale", "sells", "profile"] = Field(
        description="This sale, a stored sell this year, or the profile's realised gains."
    )
    what: str
    gain: Exact = Field(description="Signed: a loss is negative.")
    charge: ChargeOut | None = Field(description="Null when its tax cannot be estimated.")
    cannot_estimate: str | None


class SetOffStepOut(BaseModel):
    loss: Loss
    against: ChargeOut
    amount: Exact
    rule: str = Field(description="The code of the set-off rule that allows it.")


class LossOut(BaseModel):
    loss: Loss
    amount: Exact = Field(
        description="This year's net losses, what each charge's losses leave after its own "
        "gains; or the profile's losses carried in."
    )
    set_off: Exact
    carried_forward: Exact


class ChargeLineOut(BaseModel):
    charge: ChargeOut
    gains: Exact
    netted: Exact = Field(
        description="Losses taxed the same way, netted against these gains before any set-off."
    )
    set_off: Exact = Field(description="Net losses of other charges or carried in.")
    remaining: Exact
    exemption_used: Exact
    taxable: Exact
    tax: Exact = Field(description="Taxable times the rate, half to even to 4 places.")


class YearTaxOut(BaseModel):
    losses: list[LossOut]
    steps: list[SetOffStepOut] = Field(description="Each loss set off against a charge, in order.")
    charges: list[ChargeLineOut]
    cannot_estimate: list[str]
    complete: bool
    tax: Exact
    surcharge: Exact
    cess: Exact
    total: Exact | None = Field(description="Null while any item cannot be estimated.")
    short_carried_forward: Exact
    long_carried_forward: Exact


def _year_tax(year: YearTax) -> YearTaxOut:
    return YearTaxOut(
        losses=[
            LossOut(
                loss=line.loss,
                amount=line.amount,
                set_off=line.set_off,
                carried_forward=line.carried_forward,
            )
            for line in year.losses
        ],
        steps=[
            SetOffStepOut(
                loss=step.loss, against=_charge(step.charge), amount=step.amount, rule=step.rule
            )
            for step in year.steps
        ],
        charges=[
            ChargeLineOut(
                charge=_charge(line.charge),
                gains=line.gains,
                netted=line.netted,
                set_off=line.set_off,
                remaining=line.remaining,
                exemption_used=line.exemption_used,
                taxable=line.taxable,
                tax=line.tax,
            )
            for line in year.charges
        ],
        cannot_estimate=list(year.cannot_estimate),
        complete=year.complete,
        tax=year.tax,
        surcharge=year.surcharge,
        cess=year.cess,
        total=year.total if year.complete else None,
        short_carried_forward=year.carried_forward(TaxTerm.SHORT),
        long_carried_forward=year.carried_forward(TaxTerm.LONG),
    )


class SetOffRuleOut(BaseModel):
    code: str
    says: str
    section: str
    status: TaxRuleStatus
    verified_on: date | None
    note: str | None
    sources: list[SourceOut]


SET_OFF_RULES_OUT = [
    SetOffRuleOut(
        code=rule.code,
        says=rule.says,
        section=rule.section,
        status=rule.status,
        verified_on=rule.verified_on,
        note=rule.note,
        sources=[SourceOut(url=item.url, passage=item.passage) for item in rule.sources],
    )
    for rule in SET_OFF_RULES
]


class YearViewOut(BaseModel):
    financial_year: int = Field(description="2026 is FY 2026-27.")
    profile_note: str | None = Field(description="Why the profile's figures are left out.")
    short_carried_in: Exact = Field(description="The profile's short-term loss carried in.")
    long_carried_in: Exact
    items: list[YearItemOut] = Field(description="Every gain and loss of the year, sale last.")
    without_sale: YearTaxOut
    with_sale: YearTaxOut
    sale_tax: Exact | None = Field(
        description="With the sale less without it; negative when the sale lowers the year's "
        "tax. Null while anything cannot be estimated."
    )
    short_carry_added: Exact = Field(
        description="What the sale adds to the short-term loss carried forward; may be negative."
    )
    long_carry_added: Exact
    cannot_estimate: list[str]
    rules: list[SetOffRuleOut] = Field(description="The set-off rules, with their passages.")


def _year_item(item: YearItem) -> YearItemOut:
    return YearItemOut(
        source="sale"
        if item.source == "sale"
        else "sells"
        if item.source == "sells"
        else "profile",
        what=item.what,
        gain=item.gain,
        charge=None if item.charge is None else _charge(item.charge),
        cannot_estimate=item.cannot_estimate,
    )


def _year(view: YearView) -> YearViewOut:
    return YearViewOut(
        financial_year=view.financial_year,
        profile_note=view.profile_note,
        short_carried_in=view.short_carried_in,
        long_carried_in=view.long_carried_in,
        items=[_year_item(item) for item in view.items],
        without_sale=_year_tax(view.without_sale),
        with_sale=_year_tax(view.with_sale),
        sale_tax=view.sale_tax,
        short_carry_added=view.with_sale.carried_forward(TaxTerm.SHORT)
        - view.without_sale.carried_forward(TaxTerm.SHORT),
        long_carry_added=view.with_sale.carried_forward(TaxTerm.LONG)
        - view.without_sale.carried_forward(TaxTerm.LONG),
        cannot_estimate=list(view.cannot_estimate),
        rules=SET_OFF_RULES_OUT,
    )


class ProfileUsedOut(BaseModel):
    financial_year: int
    slab_percent: Percent
    surcharge_percent: Percent
    cess_percent: Percent
    realised_ltcg_equity: Exact
    updated_at: IstDatetime


def _profile(profile: TaxProfile, updated_at: object) -> ProfileUsedOut:
    return ProfileUsedOut.model_validate(
        {
            "financial_year": profile.financial_year,
            "slab_percent": profile.slab_percent,
            "surcharge_percent": profile.surcharge_percent,
            "cess_percent": profile.cess_percent,
            "realised_ltcg_equity": profile.realised_ltcg_equity,
            "updated_at": updated_at,
        }
    )


class TermTotalOut(BaseModel):
    term: TaxTerm | None = Field(description="Null for parts with no term.")
    quantity: Exact
    proceeds: Exact = Field(description="Proceeds less sale fees and exit load.")
    cost: Exact = Field(description="Cost plus buying fees.")
    gain: Exact
    parts: int


class WaitOut(BaseModel):
    on: date = Field(description="The first long-term date of the lots named.")
    days: int
    lots: list[str]
    total_now: Exact | None
    total_then: Exact | None
    change: Exact | None = Field(description="Total then less total now; negative saves tax.")
    reason: str | None = Field(description="Why the change cannot be worked out.")


class LoadSourceOut(BaseModel):
    url: str
    title: str
    passage: str = Field(description="Verbatim from the page.")


class LoadWaitOut(BaseModel):
    on: date = Field(description="The day the named lots' exit load changes.")
    days: int
    lots: list[str]
    load_now: Exact
    load_then: Exact
    change: Exact = Field(description="Load then less load now; negative saves the difference.")


class PriceUsedOut(BaseModel):
    value: Exact
    source: Literal["close", "nav", "entered"]
    day: date | None = Field(description="The close's session or the NAV date; null if entered.")
    stale: str | None


class PreviewOut(BaseModel):
    as_of: date = Field(description="Today in IST.")
    sale_date: date
    financial_year: int
    account: HoldingAccountOut
    key: str
    isin: str | None
    amfi_code: int | None
    symbol: str | None
    name: str
    tax_asset_class: TaxAssetClass | None
    tax_class_reason: str | None = Field(description="Why no rule can be chosen for the class.")
    quantity: Exact
    held: Exact = Field(description="Units in the account's open lots on the sale date.")
    price: PriceUsedOut
    proceeds: Exact = Field(description="Quantity times price, half to even to 4 places.")
    lots: list[PreviewLotOut] = Field(description="FIFO, oldest lot first.")
    totals: list[TermTotalOut] = Field(description="Sellable parts by term: short, long, none.")
    locked_quantity: Exact
    locked_note: str | None
    estimate: TaxEstimateOut = Field(description="This sale alone, rule by rule, before set-off.")
    exemption: ExemptionUsedOut
    year: YearViewOut = Field(
        description="The sale's financial year after set-off, with the sale and without it."
    )
    waiting: list[WaitOut] = Field(
        description=f"Short-term lots turning long-term within {WAIT_WINDOW_DAYS} days."
    )
    price_note: str
    exit_load: ScheduleOut | None = Field(description="The scheme's entered exit load schedule.")
    exit_load_note: str | None = Field(
        description="For a scheme with no schedule entered: says so. Null for a share or ETF."
    )
    exit_load_total: Exact = Field(description="The exit load on the sellable lots.")
    exit_load_sources: list[LoadSourceOut] = Field(
        description="Why the load comes off the consideration and so off the gain."
    )
    exit_load_sources_read_on: date
    proceeds_after_load: Exact = Field(
        description="Proceeds of the sellable lots less sale fees and exit load."
    )
    load_waiting: list[LoadWaitOut] = Field(
        description="Lots whose exit load changes on a later day, at the same price."
    )
    profile: ProfileUsedOut
    disclaimer: str


def _decimal(text: str, name: str) -> Decimal:
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"The {name} is not a number."
        ) from None
    if not value.is_finite():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"The {name} is not a number.")
    return value


def _account(row: Account) -> HoldingAccountOut:
    return HoldingAccountOut(
        id=row.id, kind=row.kind, institution=row.institution, number=row.number
    )


def _totals(lots: list[PreviewLotOut]) -> list[TermTotalOut]:
    order: list[TaxTerm | None] = [TaxTerm.SHORT, TaxTerm.LONG, None]
    out = []
    for term in order:
        members = [lot for lot in lots if not lot.locked and lot.term.term == term]
        if not members:
            continue
        out.append(
            TermTotalOut(
                term=term,
                quantity=sum((lot.quantity for lot in members), Decimal(0)),
                proceeds=sum(
                    (lot.proceeds - lot.sale_fees - lot.exit_load for lot in members), Decimal(0)
                ),
                cost=sum((lot.cost + lot.acquisition_fees for lot in members), Decimal(0)),
                gain=sum((lot.gain for lot in members), Decimal(0)),
                parts=len(members),
            )
        )
    return out


@router.post("/preview", responses=problems(404, 422))
def sell_preview(body: PreviewIn, db: Db, now: Now) -> PreviewOut:
    """What selling `quantity` of one holding in one account would cost in tax: the FIFO lots
    used, each lot's gain and term under the stored rules, the tax at the profile's rates, the
    112A exemption left this year, and what waiting for a short-term lot to turn long-term
    would change. Nothing is stored and nothing is sold.
    """
    quantity = _decimal(body.quantity, "quantity")
    price = None if body.price is None or not body.price.strip() else _decimal(body.price, "price")
    try:
        found = preview(
            db,
            account_id=body.account_id,
            target_key=body.target.strip(),
            quantity=quantity,
            sale_date=body.sale_date,
            price=price,
            now=now,
        )
    except PreviewNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except PreviewRefusedError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    target = found.target
    whole = isinstance(target, Instrument)
    worked = found.worked
    lots = [
        PreviewLotOut.model_validate(
            {
                **_part(lot.item, whole, lot.locked),
                "months_held": lot.months_held,
                "days_held": lot.days_held,
                "days_to_long_term": lot.days_to_long_term,
                "locked_until": lot.locked_until,
                "locked": lot.locked,
                "load": _lot_load(lot.load),
            }
        )
        for lot in worked.lots
    ]
    locked = [lot for lot in lots if lot.locked]
    locked_quantity = sum((lot.quantity for lot in locked), Decimal(0))
    locked_note = None
    if locked:
        until = max(lot.locked_until for lot in locked if lot.locked_until is not None)
        locked_note = (
            f"{locked_quantity.normalize():f} of the units asked are in ELSS lots still locked, "
            f"the last until {day_text(until)}. They cannot be "
            "redeemed before then, so they are shown and left out of the totals and the tax."
        )
    exit_load_note = None
    if isinstance(target, Scheme) and found.exit_load is None:
        exit_load_note = (
            "Exit load: not entered for this scheme, so the proceeds have none. Enter it from "
            "the scheme document on the scheme's sheet in Funds."
        )
    sellable = [lot for lot in lots if not lot.locked]
    return PreviewOut(
        as_of=found.today,
        sale_date=found.sale_date,
        financial_year=financial_year(found.sale_date),
        account=_account(found.account),
        key=target.isin if isinstance(target, Instrument) else str(target.amfi_code),
        isin=target.isin if isinstance(target, Instrument) else None,
        amfi_code=target.amfi_code if isinstance(target, Scheme) else None,
        symbol=target.symbol if isinstance(target, Instrument) else None,
        name=target.name,
        tax_asset_class=found.tax_class.asset_class,
        tax_class_reason=found.tax_class.reason,
        quantity=found.quantity.normalize() if whole else found.quantity,
        held=found.held.normalize() if whole else found.held,
        price=PriceUsedOut(
            value=found.price.value,
            source="close"
            if found.price.source == "close"
            else "nav"
            if found.price.source == "nav"
            else "entered",
            day=found.price.day,
            stale=found.price.stale,
        ),
        proceeds=found.proceeds,
        lots=lots,
        totals=_totals(lots),
        locked_quantity=locked_quantity,
        locked_note=locked_note,
        estimate=_estimate(worked.estimate),
        exemption=_used(worked.exemption),
        year=_year(worked.year),
        waiting=[
            WaitOut(
                on=line.on,
                days=line.days,
                lots=list(line.lots),
                total_now=line.total_now,
                total_then=line.total_then,
                change=line.change,
                reason=line.reason,
            )
            for line in found.waiting
        ],
        price_note=PRICE_NOTE,
        exit_load=None if found.exit_load is None else schedule_out(found.exit_load),
        exit_load_note=exit_load_note,
        exit_load_total=worked.exit_load,
        exit_load_sources=[LoadSourceOut(**source) for source in exit_loads.SOURCES],
        exit_load_sources_read_on=exit_loads.SOURCES_READ_ON,
        proceeds_after_load=sum(
            (lot.proceeds - lot.sale_fees - lot.exit_load for lot in sellable), Decimal(0)
        ),
        load_waiting=[
            LoadWaitOut(
                on=line.on,
                days=line.days,
                lots=list(line.lots),
                load_now=line.load_now,
                load_then=line.load_then,
                change=line.change,
            )
            for line in found.load_waiting
        ],
        profile=_profile(found.profile, found.profile_updated_at),
        disclaimer=DISCLAIMER,
    )


class RealisedPartOut(SoldPartOut):
    sale_transaction_id: int
    account: HoldingAccountOut
    key: str
    name: str
    symbol: str | None
    tax_asset_class: TaxAssetClass | None
    section: str | None = Field(description="The section of the part's rule; null with no rule.")


class RealisedGroupOut(BaseModel):
    tax_asset_class: TaxAssetClass | None = Field(description="Null when the class is not settled.")
    term: TaxTerm | None
    gain: Exact
    parts: int


class RealisedYearOut(BaseModel):
    profile_note: str | None = Field(description="Why the profile's figures are left out.")
    short_carried_in: Exact = Field(description="The profile's short-term loss carried in.")
    long_carried_in: Exact
    profile_items: list[YearItemOut] = Field(
        description="The profile's gains realised outside this ledger; the sells are the parts."
    )
    tax: YearTaxOut = Field(description="The year after set-off, as a preview's without its sale.")
    covered_total: Exact = Field(
        description="Tax, surcharge and cess on what can be estimated, even when the total is null."
    )
    rules: list[SetOffRuleOut] = Field(description="The set-off rules, with their passages.")


class RealisedOut(BaseModel):
    financial_year: int = Field(description="2026 is FY 2026-27.")
    start: date
    before: date = Field(description="The first day after the year.")
    years: list[int] = Field(
        description="Financial years with a stored sell or switch-out, and the current one."
    )
    parts: list[RealisedPartOut] = Field(description="Every sold part of a lot, oldest first.")
    groups: list[RealisedGroupOut] = Field(description="By asset class, then term.")
    estimate: TaxEstimateOut
    exemption: ExemptionUsedOut = Field(
        description="What the profile and these sells used of the 112A exemption."
    )
    year: RealisedYearOut
    profile: ProfileUsedOut
    disclaimer: str


FinancialYearQuery = Annotated[
    int | None,
    Query(ge=2000, le=2100, description="The first year of the financial year; now if null."),
]


def _realised(db: Db, now: datetime, fy: int | None) -> RealisedYear:
    today = now.astimezone(IST).date()
    return realised_year(db, fy if fy is not None else financial_year(today), today)


def _realised_part(r: RealisedItem) -> RealisedPartOut:
    target = r.target
    return RealisedPartOut.model_validate(
        {
            **_part(r.item, isinstance(target, Instrument)),
            "sale_transaction_id": r.item.match.sale,
            "account": _account(r.account),
            "key": target.isin if isinstance(target, Instrument) else str(target.amfi_code),
            "name": target.name,
            "symbol": target.symbol if isinstance(target, Instrument) else None,
            "tax_asset_class": r.tax_class.asset_class,
            "section": None if r.item.rule is None else r.item.rule.section,
        }
    )


@router.get("/realised", responses=problems(422))
def realised_gains(db: Db, now: Now, fy: FinancialYearQuery = None) -> RealisedOut:
    """Gains from the sells already entered in a financial year, by asset class and term, and
    the year's tax after set-off with the profile's figures, as a preview works it without its
    sale.
    """
    found = _realised(db, now, fy)
    return RealisedOut(
        financial_year=found.financial_year,
        start=found.start,
        before=found.before,
        years=realised_years(db, now.astimezone(IST).date()),
        parts=[_realised_part(r) for r in found.items],
        groups=[
            RealisedGroupOut(
                tax_asset_class=group.asset_class,
                term=group.term,
                gain=group.gain,
                parts=group.parts,
            )
            for group in found.groups
        ],
        estimate=_estimate(found.estimate),
        exemption=_used(found.exemption),
        year=RealisedYearOut(
            profile_note=found.inputs.profile_note,
            short_carried_in=found.inputs.short_carried_in,
            long_carried_in=found.inputs.long_carried_in,
            profile_items=[
                _year_item(item) for item in found.inputs.items if item.source == "profile"
            ],
            tax=_year_tax(found.tax),
            covered_total=found.tax.total,
            rules=SET_OFF_RULES_OUT,
        ),
        profile=_profile(found.profile, found.profile_updated_at),
        disclaimer=DISCLAIMER,
    )


CSV_COLUMNS = (
    "sold_on",
    "sale_transaction_id",
    "account",
    "key",
    "name",
    "symbol",
    "tax_asset_class",
    "origin",
    "acquired_on",
    "quantity",
    "proceeds",
    "sale_fees",
    "exit_load",
    "cost",
    "acquisition_fees",
    "gain",
    "stt_paid",
    "term",
    "rule_code",
    "section",
    "tax",
    "cannot_estimate",
)
CSV_TEXT = {"account", "key", "name", "symbol", "origin", "rule_code", "section", "cannot_estimate"}


def _cell(column: str, value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    text = "" if value is None else str(value)
    # A spreadsheet runs a cell starting with one of these as a formula.
    if column in CSV_TEXT and text[:1] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


def _csv_row(r: RealisedItem) -> list[str]:
    part = _realised_part(r).model_dump(mode="json")
    held = r.account
    kind = "demat," if held.kind is AccountKind.DEMAT else "folio"
    part |= {
        "account": f"{held.institution} {kind} {held.number}",
        "term": part["term"]["term"],
        "rule_code": part["term"]["rule_code"],
    }
    return [_cell(column, part[column]) for column in CSV_COLUMNS]


@router.get(
    "/realised.csv",
    response_class=Response,
    responses={
        200: {
            "content": {"text/csv": {"schema": {"type": "string"}}},
            "description": "One row per sold part of a lot, with exact decimals and no totals.",
        },
        **problems(422),
    },
)
def realised_gains_csv(db: Db, now: Now, fy: FinancialYearQuery = None) -> Response:
    """The realised parts of a financial year as CSV, the rows of `GET /api/tax/realised`."""
    found = _realised(db, now, fy)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerows(_csv_row(r) for r in found.items)
    year = found.financial_year
    name = f"realised-gains-fy-{year}-{(year + 1) % 100:02d}.csv"
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
