"""The sell preview and the realised gains of a financial year, computed when read and never
stored. Nothing here sells, delays a sale or suggests one: it only shows what a sale Kushagra
describes would cost in tax under the stored rules.

Lots. The preview adds the sale to the holding's ledger as one more disposal and replays it
through the lot engine, so FIFO and the shares of cost and proceeds are the engine's, with its
cumulative rounding, exactly as if the sale had been entered. Proceeds are the quantity times
the price, rounded half to even to 4 places, before any sale charges.

Rule. Each lot's term and rule come from `choose_rule` for the holding's tax asset class and
the two dates. A scheme's class is Kushagra's override, else the class its SEBI category
settles; a scheme whose category does not settle it needs review, and its lots cannot be
estimated until he sets a class in Settings. A listed share lot
without STT paid on its purchase is outside sections 111A and 112A, which no stored rule
covers. An ELSS lot before its lock ends cannot be sold, so it is shown and left out.

Exemption. The 112A exemption left for the sale's financial year is the year's amount less
the long-term gains already taxed under an exemption rule that year: the profile's
`realised_ltcg_equity` when the profile is for that year, plus every stored sell that year.

Exit load. For a scheme with an exit load schedule entered, each lot's part pays the tier that
applies on the sale date by the lot's own allotment date, as a percent of its share of the
proceeds. SEBI's repurchase price is the NAV less the load, so the consideration received is
net of it, and the load comes off that part's gain (`exit_loads.SOURCES`). Each lot also shows
when its load changes to the next tier, and lots changing on one day are grouped into a line
of what waiting would save in load at the same price. A scheme with no schedule has no load.

Year. The sale's financial year is worked twice, with the sale and without it, under
`setoff`: the profile's realised gains and carried-forward losses (when the profile is for that
year), every stored sell that year, and the sale's own parts, each loss set off where the rules
allow. The sale's tax is the difference, so a loss shows what it saves on the year's other
gains. The estimate above it stays as the sale taken alone, rule by rule.

Waiting. For each short-term lot that turns long-term within 60 days, the same sale at the
same price is worked again on its first long-term date, and the difference in the sale's tax
for the year is shown, with the exit load of that date. The price is held constant; prices
move.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import Reconciliation, broker_book, check
from alphapulse.holdings.lots import TaxClass, Term, origin_names, tax_class_of, term_of
from alphapulse.holdings.valuation import (
    Price,
    PriceKind,
    latest_closes,
    latest_navs,
    money,
)
from alphapulse.ledger.rebuild import book_of, day_text, describe
from alphapulse.lots.engine import (
    NOT_BLOCKING,
    PRICE_PLACES,
    QUANTITY_PLACES,
    Disposal,
    LotBook,
    Match,
    Origin,
    TransactionId,
    through_demerger,
)
from alphapulse.lots.periods import months_held
from alphapulse.lots.store import (
    Holding,
    InstrumentHolding,
    SchemeHolding,
    first_held,
    holdings,
    stored_lots,
)
from alphapulse.models import Account, Instrument, Scheme, Transaction
from alphapulse.models.enums import (
    TaxAssetClass,
    TaxRateKind,
    TaxRuleStatus,
    TaxTerm,
    TransactionType,
)
from alphapulse.tax.estimate import Estimate, Taxed, estimate, indexation_reason
from alphapulse.tax.exit_loads import Applied, Schedule, applied, load_amount, schedule_of
from alphapulse.tax.profile import TaxProfile, tax_profile
from alphapulse.tax.rules import SECTION_112, SECTION_SLAB, Rule, stored_rules
from alphapulse.tax.setoff import Charge, YearItem, YearTax, year_tax

# Above every id Postgres can give a transaction, so neither collides with a stored one, and both
# sell after every sale already entered for their day: first the sale of the oldest units, then
# the previewed one.
EARLIER_SALE = TransactionId(2**63 - 2)
PREVIEW_SALE = TransactionId(2**63 - 1)
WAIT_WINDOW_DAYS = 60
HORIZON_DAYS = 365
TERM_ORDER = (TaxTerm.SHORT, TaxTerm.LONG, None)


class PreviewNotFoundError(LookupError):
    pass


class PreviewRefusedError(ValueError):
    """The preview cannot be worked as asked. The message says why, in words."""


def financial_year(day: date) -> int:
    """The first year of the financial year `day` falls in: 2026 for FY 2026-27."""
    return day.year if day.month >= 4 else day.year - 1


def year_bounds(year: int) -> tuple[date, date]:
    return date(year, 4, 1), date(year + 1, 4, 1)


# Section 55(2)(ac) values a share acquired before this date at its 31 Jan 2018 fair value
# when that is higher than its cost.
GRANDFATHERED_BEFORE = date(2018, 2, 1)


def demerger_2018_reason(acquired_on: date) -> str:
    return (
        f"The lot was acquired on {day_text(acquired_on)}, before 1 Feb 2018, and a demerger "
        "apportioned its cost. Its long-term gain needs the fair value on 31 Jan 2018, and "
        "nothing stored says how a demerger divides that value, so its tax is not worked out."
    )


def stt_reason(acquired_on: date) -> str:
    return (
        f"The lot bought on {day_text(acquired_on)} has no STT paid on its purchase, so "
        "sections 111A and 112A may not apply, and no stored rule covers it."
    )


@dataclass(frozen=True)
class Classified:
    """One part of one lot sold, with its term, rule and why its tax cannot be estimated."""

    match: Match
    origin: str
    stt_paid: bool
    term: Term
    rule: Rule | None
    cannot_estimate: str | None
    # The exit load this part pays, which comes off the consideration received.
    exit_load: Decimal = Decimal(0)

    @property
    def gain(self) -> Decimal:
        m = self.match
        return m.proceeds - m.sale_fees - self.exit_load - m.cost - m.acquisition_fees

    def taxed(self) -> Taxed:
        return Taxed(self.gain, self.rule, self.cannot_estimate)


def classify(
    match: Match,
    origin: str,
    stt_paid: bool,
    tax_class: TaxClass,
    rules: Sequence[Rule],
    exit_load: Decimal = Decimal(0),
) -> Classified:
    term = term_of(list(rules), tax_class, match.acquired_on, match.sold_on)
    rule = next((rule for rule in rules if rule.code == term.rule_code), None)
    reason = term.reason if term.term is None else None
    if reason is None and rule is not None:
        if tax_class.asset_class is TaxAssetClass.LISTED_EQUITY_SHARE and not stt_paid:
            reason = stt_reason(match.acquired_on)
        elif (
            tax_class.asset_class is TaxAssetClass.LISTED_EQUITY_SHARE
            and match.acquired_on < GRANDFATHERED_BEFORE
            and through_demerger(match.lot)
        ):
            reason = demerger_2018_reason(match.acquired_on)
        elif rule.indexation:
            reason = indexation_reason(rule)
    return Classified(match, origin, stt_paid, term, rule, reason, exit_load)


@dataclass(frozen=True)
class RealisedItem:
    account: Account
    target: Instrument | Scheme
    tax_class: TaxClass
    item: Classified


def _target_of(session: Session, holding: Holding) -> Instrument | Scheme:
    if isinstance(holding, InstrumentHolding):
        return session.get_one(Instrument, holding.instrument_id)
    return session.get_one(Scheme, holding.scheme_id)


def realised_items(
    session: Session,
    rules: Sequence[Rule],
    year: int,
    *,
    books: Mapping[Holding, LotBook] | None = None,
    tax_classes: Mapping[Holding, TaxClass] | None = None,
) -> list[RealisedItem]:
    """Every stored sell's matches in the financial year, oldest sale first. A caller that has
    already replayed the books or read the tax classes passes them, so they are not read again.
    """
    start, before = year_bounds(year)
    found = []
    for holding in holdings(session):
        book = (
            books[holding] if books is not None and holding in books else book_of(session, holding)
        )
        matches = [m for m in book.matches if start <= m.sold_on < before]
        if not matches:
            continue
        target = _target_of(session, holding)
        known = tax_classes.get(holding) if tax_classes is not None else None
        tax_class = known if known is not None else tax_class_of(session, target)
        names = origin_names(session, list(book.lots))
        rows = stored_lots(session, holding, book)
        account = session.get_one(Account, holding.account_id)
        for m in matches:
            row = rows.get(m.lot)
            stt = row is not None and row.stt_paid
            found.append(
                RealisedItem(
                    account, target, tax_class, classify(m, names[m.lot], stt, tax_class, rules)
                )
            )
    return sorted(
        found, key=lambda r: (r.item.match.sold_on, r.item.match.sale, r.item.match.acquired_on)
    )


@dataclass(frozen=True)
class ExemptionUsed:
    """What earlier sales in a financial year used of the yearly exemption."""

    financial_year: int
    # The profile's `realised_ltcg_equity`, counted only when the profile is for this year.
    from_profile: Decimal
    profile_note: str | None
    # The net long-term gain of stored sells that year under an exemption rule.
    from_sells: Decimal
    sells: int
    # Why what was used is not known: a sell that year whose rule could not be chosen.
    unknown: str | None

    @property
    def used(self) -> Decimal:
        return max(Decimal(0), self.from_profile + self.from_sells)


def _profile_part(profile: TaxProfile, year: int) -> tuple[Decimal, str | None]:
    if profile.financial_year == year:
        return profile.realised_ltcg_equity, None
    return Decimal(0), (
        f"The profile's realised gains and carried-forward losses are for FY "
        f"{profile.financial_year}-{(profile.financial_year + 1) % 100:02d}, not FY {year}-"
        f"{(year + 1) % 100:02d}, so they are left out."
    )


def exemption_used(profile: TaxProfile, year: int, items: Sequence[RealisedItem]) -> ExemptionUsed:
    from_profile, note = _profile_part(profile, year)
    counted = [r for r in items if r.item.rule is not None and r.item.rule.exemption is not None]
    unclear = [r for r in items if r.item.rule is None]
    unknown = None
    if unclear:
        first = unclear[0].item
        unknown = (
            f"The exemption left this year is not known: {len(unclear)} sold "
            f"{'part' if len(unclear) == 1 else 'parts'} of lots this year have no rule. The "
            f"first, sold on {day_text(first.match.sold_on)}: {first.term.reason}"
        )
    return ExemptionUsed(
        financial_year=year,
        from_profile=from_profile,
        profile_note=note,
        from_sells=sum((r.item.gain for r in counted), Decimal(0)),
        sells=len({r.item.match.sale for r in counted}),
        unknown=unknown,
    )


def charge_of(rule: Rule | None, profile: TaxProfile) -> Charge | None:
    """How a gain under `rule` is taxed, or None when the rule states no usable rate."""
    if rule is None or rule.term is None or rule.indexation:
        return None
    if rule.rate_kind is TaxRateKind.PERCENT and rule.rate_percent is not None:
        return Charge(rule.term, rule.rate_percent, "rule", rule.exemption, rule.section)
    if rule.rate_kind is TaxRateKind.SLAB:
        return Charge(rule.term, profile.slab_percent, "slab", None, rule.section)
    return None


def _equity_charge(
    rules: Sequence[Rule], term: TaxTerm, day: date, profile: TaxProfile
) -> Charge | None:
    found = [
        rule
        for rule in rules
        if rule.asset_class is TaxAssetClass.LISTED_EQUITY_SHARE
        and rule.term is term
        and rule.status is TaxRuleStatus.VERIFIED
        and rule.covers(day, day)
    ]
    return charge_of(found[0], profile) if len(found) == 1 else None


def _other_long_charge(rules: Sequence[Rule], day: date) -> Charge | None:
    # Section 112 (197 of the 2025 Act) taxes every other long-term gain at one rate; a
    # profile figure has no asset, so its rate is the one every such rule in force agrees on.
    rates = {
        rule.rate_percent
        for rule in rules
        if rule.term is TaxTerm.LONG
        and rule.status is TaxRuleStatus.VERIFIED
        and rule.rate_kind is TaxRateKind.PERCENT
        and rule.exemption is None
        and not rule.indexation
        and (rule.transfer_from is None or rule.transfer_from <= day)
        and (rule.transfer_before is None or day < rule.transfer_before)
    }
    if len(rates) != 1:
        return None
    rate = rates.pop()
    return None if rate is None else Charge(TaxTerm.LONG, rate, "rule", None, SECTION_112)


PROFILE_GAINS = (
    ("realised_stcg_equity", "Short-term, equity (111A)"),
    ("realised_ltcg_equity", "Long-term, equity (112A)"),
    ("realised_stcg_slab", "Short-term at slab"),
    ("realised_ltcg_other", "Long-term, other (112)"),
)


def profile_items(profile: TaxProfile, rules: Sequence[Rule], day: date) -> list[YearItem]:
    """The profile's gains realised outside this ledger, each a year item, for a sale on
    `day` in the profile's financial year.
    """
    charges = {
        "realised_stcg_equity": _equity_charge(rules, TaxTerm.SHORT, day, profile),
        "realised_ltcg_equity": _equity_charge(rules, TaxTerm.LONG, day, profile),
        "realised_stcg_slab": Charge(
            TaxTerm.SHORT, profile.slab_percent, "slab", None, SECTION_SLAB
        ),
        "realised_ltcg_other": _other_long_charge(rules, day),
    }
    items = []
    for field_name, label in PROFILE_GAINS:
        amount: Decimal = getattr(profile, field_name)
        if amount == 0:
            continue
        charge = charges[field_name]
        items.append(
            YearItem(
                source="profile",
                what=f"Profile: {label}",
                gain=amount,
                charge=charge,
                cannot_estimate=None
                if charge is not None
                else f"No single verified rule gives the rate for the profile's {label.lower()} "
                "gains.",
            )
        )
    return items


def year_item(source: str, what: str, item: Classified, profile: TaxProfile) -> YearItem:
    charge = None if item.cannot_estimate is not None else charge_of(item.rule, profile)
    reason = item.cannot_estimate
    if charge is None and reason is None:
        reason = item.term.reason or f"{what}: no rule gives its rate."
    return YearItem(source, what, item.gain, charge, reason)


def _name(target: Instrument | Scheme) -> str:
    return (target.symbol if isinstance(target, Instrument) else None) or target.name


@dataclass(frozen=True)
class YearInputs:
    """A financial year's gains and losses before any sale: the profile's realised figures and
    carried-forward losses when the profile is for that year, then every stored sell.
    """

    financial_year: int
    # Why the profile's figures are left out, when it is for another year.
    profile_note: str | None
    short_carried_in: Decimal
    long_carried_in: Decimal
    items: tuple[YearItem, ...]

    def tax(self, profile: TaxProfile, extra: Sequence[YearItem] = ()) -> YearTax:
        return year_tax(
            [*self.items, *extra],
            profile,
            short_carried=self.short_carried_in,
            long_carried=self.long_carried_in,
        )


def year_inputs(
    profile: TaxProfile, rules: Sequence[Rule], day: date, sells: Sequence[RealisedItem]
) -> YearInputs:
    """`day` picks the stored rates for the profile's figures and names the financial year."""
    year = financial_year(day)
    _, note = _profile_part(profile, year)
    counted = note is None
    return YearInputs(
        financial_year=year,
        profile_note=note,
        short_carried_in=profile.short_term_loss_carried if counted else Decimal(0),
        long_carried_in=profile.long_term_loss_carried if counted else Decimal(0),
        items=(
            *(profile_items(profile, rules, day) if counted else []),
            *(
                year_item(
                    "sells",
                    f"{_name(r.target)}, sold {day_text(r.item.match.sold_on)}: {r.item.origin}",
                    r.item,
                    profile,
                )
                for r in sells
            ),
        ),
    )


@dataclass(frozen=True)
class YearView:
    """The sale's financial year with and without the sale: every gain and loss, set off
    under `setoff.SET_OFF_RULES`, and what is carried forward.
    """

    financial_year: int
    # Why the profile's figures are left out, when it is for another year.
    profile_note: str | None
    short_carried_in: Decimal
    long_carried_in: Decimal
    items: tuple[YearItem, ...]
    without_sale: YearTax
    with_sale: YearTax

    @property
    def cannot_estimate(self) -> tuple[str, ...]:
        """Why the year's tax is not known, with the sale or without it."""
        reasons = [*self.with_sale.cannot_estimate, *self.without_sale.cannot_estimate]
        return tuple(dict.fromkeys(reasons))

    @property
    def sale_tax(self) -> Decimal | None:
        """What the sale adds to the year's tax; negative when it lowers it."""
        if self.cannot_estimate:
            return None
        return self.with_sale.total - self.without_sale.total


def year_view(
    profile: TaxProfile,
    rules: Sequence[Rule],
    day: date,
    sells: Sequence[RealisedItem],
    sale: Sequence[YearItem],
) -> YearView:
    base = year_inputs(profile, rules, day, sells)
    return YearView(
        financial_year=base.financial_year,
        profile_note=base.profile_note,
        short_carried_in=base.short_carried_in,
        long_carried_in=base.long_carried_in,
        items=(*base.items, *sale),
        without_sale=base.tax(profile),
        with_sale=base.tax(profile, sale),
    )


@dataclass(frozen=True)
class LotLoad:
    """The exit load on one lot's part of the sale, from the scheme's schedule."""

    applied: Applied
    amount: Decimal
    # From the day after the tier ends, at the same price.
    next_amount: Decimal | None
    days_to_change: int | None


@dataclass(frozen=True)
class PreviewLot:
    item: Classified
    months_held: int
    days_held: int
    days_to_long_term: int | None
    locked_until: date | None
    locked: bool
    load: LotLoad | None = None


@dataclass(frozen=True)
class Worked:
    """The sale worked on one date."""

    on: date
    lots: tuple[PreviewLot, ...]
    # This sale alone, rule by rule, before any set-off.
    estimate: Estimate
    exemption: ExemptionUsed
    year: YearView

    @property
    def sellable(self) -> list[PreviewLot]:
        return [lot for lot in self.lots if not lot.locked]

    @property
    def exit_load(self) -> Decimal:
        return sum((lot.item.exit_load for lot in self.sellable), Decimal(0))


@dataclass(frozen=True)
class WaitLine:
    on: date
    days: int
    lots: tuple[str, ...]
    total_now: Decimal | None
    total_then: Decimal | None
    change: Decimal | None
    reason: str | None


@dataclass(frozen=True)
class LoadWait:
    """Lots whose exit load changes on one day, and what that saves at the same price."""

    on: date
    days: int
    lots: tuple[str, ...]
    load_now: Decimal
    load_then: Decimal

    @property
    def change(self) -> Decimal:
        return self.load_then - self.load_now


@dataclass(frozen=True)
class PricePick:
    value: Decimal
    # `close` or `nav` when read from what is stored, `entered` when given.
    source: str
    day: date | None
    stale: str | None


@dataclass(frozen=True)
class Preview:
    today: date
    sale_date: date
    account: Account
    target: Instrument | Scheme
    tax_class: TaxClass
    quantity: Decimal
    held: Decimal
    price: PricePick
    proceeds: Decimal
    profile: TaxProfile
    profile_updated_at: datetime
    worked: Worked
    waiting: tuple[WaitLine, ...] = field(default=())
    # A scheme's exit load schedule; None for a share or ETF, or when none is entered.
    exit_load: Schedule | None = None
    load_waiting: tuple[LoadWait, ...] = field(default=())


def _find_target(session: Session, key: str) -> Instrument | Scheme:
    found: Instrument | Scheme | None
    if key.isdigit():
        found = session.scalars(select(Scheme).where(Scheme.amfi_code == int(key))).one_or_none()
    else:
        found = session.scalars(select(Instrument).where(Instrument.isin == key)).one_or_none()
    if found is None:
        raise PreviewNotFoundError(f"No instrument or scheme is {key}.")
    return found


def available(book: LotBook, on: date) -> Decimal:
    """The units the lots can sell on `on`."""
    return sum(
        (lot.remaining_quantity for lot in book.lots if lot.available_from <= on), Decimal(0)
    )


def _fits(value: Decimal, places: int) -> bool:
    return value.is_finite() and value == round(value, places)


def _units(quantity: Decimal) -> str:
    return f"{quantity.normalize():f}"


def _holding(session: Session, account: Account, target: Instrument | Scheme) -> Holding:
    holding: Holding
    if isinstance(target, Instrument):
        holding = InstrumentHolding(account.id, target.id)
    else:
        holding = SchemeHolding(account.id, target.id)
    if first_held(session, holding) is None:
        name = target.symbol if isinstance(target, Instrument) else target.name
        raise PreviewNotFoundError(f"Account {account.id} has no transaction in {name}.")
    return holding


def _price(
    session: Session, target: Instrument | Scheme, given: Decimal | None, today: date
) -> PricePick:
    if given is not None:
        if not _fits(given, PRICE_PLACES) or given <= 0:
            raise PreviewRefusedError(
                f"The price must be above zero with at most {PRICE_PLACES} decimal places."
            )
        return PricePick(given, "entered", None, None)
    stored: Price | None
    if isinstance(target, Instrument):
        stored = latest_closes(session, [target.id], today).get(target.id)
    else:
        stored = latest_navs(session, [target.id], today).get(target.id)
    if stored is None:
        what = "daily close" if isinstance(target, Instrument) else "NAV"
        raise PreviewRefusedError(f"No {what} is stored for this holding. Enter a price.")
    source = "close" if stored.kind is PriceKind.CLOSE else "nav"
    return PricePick(stored.value, source, stored.day, stored.stale)


def check_quantity(target: Instrument | Scheme, quantity: Decimal, held: Decimal) -> None:
    if not _fits(quantity, QUANTITY_PLACES) or quantity <= 0:
        raise PreviewRefusedError(
            f"The quantity must be above zero with at most {QUANTITY_PLACES} decimal places."
        )
    if isinstance(target, Instrument) and quantity != quantity.to_integral_value():
        raise PreviewRefusedError("Shares and ETF units are sold in whole units.")
    if quantity > held:
        raise PreviewRefusedError(
            f"The account holds {_units(held)} units, fewer than the {_units(quantity)} asked."
        )


def check_book(book: LotBook) -> None:
    issues = [describe(i, book) for i in book.issues if i.kind not in NOT_BLOCKING]
    if issues:
        raise PreviewRefusedError(
            "The holding's lots do not add up, so its tax preview is off until the ledger is "
            f"fixed. {' '.join(issues)}"
        )


def check_broker(
    session: Session, account: Account, target: Instrument | Scheme, book: LotBook
) -> None:
    broker = broker_book(session)
    if broker is None or broker.account.id != account.id or not isinstance(target, Instrument):
        return
    found = check(broker, target.id, book)
    if found.status is Reconciliation.UNRECONCILED:
        raise PreviewRefusedError(
            f"Groww reported {_units(found.reported)} units on {day_text(broker.as_of)} and the "
            f"lots hold {_units(found.held or Decimal(0))}, so the holding is unreconciled and "
            "its tax preview is off until they agree. Upload the Groww trade export on Portfolio "
            "to bring in the missing trades."
        )


def preview(
    session: Session,
    *,
    account_id: int,
    target_key: str,
    quantity: Decimal,
    sale_date: date | None,
    price: Decimal | None,
    now: datetime,
    realised: dict[int, list[RealisedItem]] | None = None,
    after: Decimal = Decimal(0),
) -> Preview:
    """`realised` caches each financial year's stored sells, so a caller previewing several
    sales against the same ledger reads them once. With `after`, the oldest `after` units are
    sold today first, at the same price, and the preview prices the sale of the lots left; that
    earlier sale is not part of the figures.
    """
    today = now.astimezone(IST).date()
    on = sale_date or today
    if on < today:
        raise PreviewRefusedError(
            f"A preview is for a sale from today, {day_text(today)}. A past sale comes in with "
            "the Groww trade export, uploaded on Portfolio."
        )
    if on > today + timedelta(days=HORIZON_DAYS):
        raise PreviewRefusedError(f"A preview reaches at most {HORIZON_DAYS} days ahead.")
    account = session.get(Account, account_id)
    if account is None:
        raise PreviewNotFoundError(f"No account has id {account_id}.")
    target = _find_target(session, target_key)
    holding = _holding(session, account, target)

    book = book_of(session, holding)
    check_book(book)
    check_broker(session, account, target, book)
    held = available(book, on)
    if after < 0 or not _fits(after, QUANTITY_PLACES):
        raise PreviewRefusedError("The units sold before the sale must be a valid quantity.")
    check_quantity(target, quantity, held - after)
    picked = _price(session, target, price, today)
    proceeds = money(quantity * picked.value)
    earlier = (
        [Disposal(EARLIER_SALE, today, after, money(after * picked.value))] if after > 0 else []
    )

    rules = stored_rules(session)
    profile, updated_at = tax_profile(session)
    tax_class = tax_class_of(session, target)
    names = origin_names(session, list(book.lots))
    stt = {origin: row.stt_paid for origin, row in stored_lots(session, holding, book).items()}
    schedule = schedule_of(session, target.id) if isinstance(target, Scheme) else None
    years: dict[int, list[RealisedItem]] = {} if realised is None else realised

    def sells_in(year: int) -> list[RealisedItem]:
        if year not in years:
            years[year] = realised_items(session, rules, year)
        return years[year]

    def work(day: date) -> Worked:
        sale = Disposal(PREVIEW_SALE, day, quantity, proceeds)
        replayed = book_of(session, holding, extra=[*earlier, sale])
        return _work(
            replayed, day, names, stt, tax_class, rules, profile, sells_in, schedule, _name(target)
        )

    now_worked = work(on)
    return Preview(
        today=today,
        sale_date=on,
        account=account,
        target=target,
        tax_class=tax_class,
        quantity=quantity,
        held=held,
        price=picked,
        proceeds=proceeds,
        profile=profile,
        profile_updated_at=updated_at,
        worked=now_worked,
        waiting=_waiting(now_worked, work),
        exit_load=schedule,
        load_waiting=_load_waiting(now_worked),
    )


def _work(
    book: LotBook,
    day: date,
    names: dict[Origin, str],
    stt: dict[Origin, bool],
    tax_class: TaxClass,
    rules: Sequence[Rule],
    profile: TaxProfile,
    sells_in: Callable[[int], list[RealisedItem]],
    schedule: Schedule | None,
    name: str,
) -> Worked:
    lots = preview_lots(book, day, names, stt, tax_class, rules, schedule)
    sells = sells_in(financial_year(day))
    used = exemption_used(profile, financial_year(day), sells)
    sellable = [lot.item for lot in lots if not lot.locked]
    figures = estimate([item.taxed() for item in sellable], profile, used.used, used.unknown)
    sale = [year_item("sale", f"{name}: {item.origin}", item, profile) for item in sellable]
    return Worked(day, lots, figures, used, year_view(profile, rules, day, sells, sale))


def preview_lots(
    book: LotBook,
    day: date,
    names: dict[Origin, str],
    stt: dict[Origin, bool],
    tax_class: TaxClass,
    rules: Sequence[Rule],
    schedule: Schedule | None,
) -> tuple[PreviewLot, ...]:
    """Each part of a lot that the previewed sale in `book` uses, classified on `day`."""
    locks = {lot.origin: lot.locked_until for lot in book.lots}
    lots = []
    for m in book.matches:
        if m.sale != PREVIEW_SALE:
            continue
        load = None if schedule is None else _load(schedule, m)
        item = classify(
            m,
            names[m.lot],
            stt.get(m.lot, False),
            tax_class,
            rules,
            Decimal(0) if load is None else load.amount,
        )
        locked_until = locks.get(m.lot)
        days_to_long = None
        if item.term.long_term_from is not None:
            days_to_long = max(0, (item.term.long_term_from - day).days)
        lots.append(
            PreviewLot(
                item=item,
                months_held=months_held(m.acquired_on, day),
                days_held=(day - m.acquired_on).days,
                days_to_long_term=days_to_long,
                locked_until=locked_until,
                locked=locked_until is not None and day < locked_until,
                load=load,
            )
        )
    return tuple(lots)


def _load(schedule: Schedule, m: Match) -> LotLoad:
    """The load on a lot's share of the redemption value, by its own allotment date."""
    found = applied(schedule, m.acquired_on, m.sold_on)
    next_amount = None
    days = None
    if found.changes_on is not None and found.next_percent is not None:
        next_amount = load_amount(m.proceeds, found.next_percent)
        days = (found.changes_on - m.sold_on).days
    return LotLoad(found, load_amount(m.proceeds, found.percent), next_amount, days)


def _load_waiting(now: Worked) -> tuple[LoadWait, ...]:
    by_day: dict[date, list[PreviewLot]] = {}
    for lot in now.sellable:
        load = lot.load
        if load is None or load.applied.changes_on is None:
            continue
        by_day.setdefault(load.applied.changes_on, []).append(lot)
    lines = []
    for day, lots in sorted(by_day.items()):
        lines.append(
            LoadWait(
                on=day,
                days=(day - now.on).days,
                lots=tuple(lot.item.origin for lot in lots),
                load_now=sum((lot.load.amount for lot in lots if lot.load), Decimal(0)),
                load_then=sum(
                    (lot.load.next_amount or Decimal(0) for lot in lots if lot.load), Decimal(0)
                ),
            )
        )
    return tuple(lines)


def _waiting(now: Worked, work: Callable[[date], Worked]) -> tuple[WaitLine, ...]:
    by_day: dict[date, list[str]] = {}
    for lot in now.sellable:
        item = lot.item
        if item.term.term is not TaxTerm.SHORT or item.term.long_term_from is None:
            continue
        if item.cannot_estimate is not None:
            continue
        days = (item.term.long_term_from - now.on).days
        if 0 < days <= WAIT_WINDOW_DAYS:
            by_day.setdefault(item.term.long_term_from, []).append(item.origin)
    lines = []
    for day, origins in sorted(by_day.items()):
        then = work(day)
        total_now = now.year.sale_tax
        total_then = then.year.sale_tax
        reason = None
        change = None
        if total_now is not None and total_then is not None:
            change = total_then - total_now
        else:
            reason = (now if total_now is None else then).year.cannot_estimate[0]
        days = (day - now.on).days
        lines.append(WaitLine(day, days, tuple(origins), total_now, total_then, change, reason))
    return tuple(lines)


@dataclass(frozen=True)
class RealisedGroup:
    asset_class: TaxAssetClass | None
    term: TaxTerm | None
    gain: Decimal
    parts: int


@dataclass(frozen=True)
class RealisedYear:
    financial_year: int
    start: date
    before: date
    items: tuple[RealisedItem, ...]
    groups: tuple[RealisedGroup, ...]
    inputs: YearInputs
    # The year after set-off, as a preview's without its sale.
    tax: YearTax
    profile: TaxProfile
    profile_updated_at: datetime


def realised_year(
    session: Session,
    year: int,
    today: date,
    *,
    rules: Sequence[Rule] | None = None,
    books: Mapping[Holding, LotBook] | None = None,
    tax_classes: Mapping[Holding, TaxClass] | None = None,
) -> RealisedYear:
    """Gains from stored sells in the financial year, by asset class and term, and the year's
    tax after set-off with the profile's figures, as a preview on `today` works it without its
    sale. A caller that has read the rules, books or tax classes passes them.
    """
    rules = stored_rules(session) if rules is None else rules
    profile, updated_at = tax_profile(session)
    items = realised_items(session, rules, year, books=books, tax_classes=tax_classes)
    start, before = year_bounds(year)
    inputs = year_inputs(profile, rules, min(max(today, start), before - timedelta(days=1)), items)
    groups: dict[tuple[TaxAssetClass | None, TaxTerm | None], list[Decimal]] = {}
    for r in items:
        groups.setdefault((r.tax_class.asset_class, r.item.term.term), []).append(r.item.gain)
    order = {klass: index for index, klass in enumerate(TaxAssetClass)}
    return RealisedYear(
        financial_year=year,
        start=start,
        before=before,
        items=tuple(items),
        groups=tuple(
            RealisedGroup(klass, term, sum(gains, Decimal(0)), len(gains))
            for (klass, term), gains in sorted(
                groups.items(),
                key=lambda pair: (
                    len(order) if pair[0][0] is None else order[pair[0][0]],
                    TERM_ORDER.index(pair[0][1]),
                ),
            )
        ),
        inputs=inputs,
        tax=inputs.tax(profile),
        profile=profile,
        profile_updated_at=updated_at,
    )


DISPOSALS = (TransactionType.SELL, TransactionType.SWITCH_OUT)


def realised_years(session: Session, today: date) -> list[int]:
    """Financial years with a stored sell or switch-out, and the current one, oldest first."""
    days = session.scalars(
        select(Transaction.trade_date).where(Transaction.type.in_(DISPOSALS)).distinct()
    )
    return sorted({financial_year(today), *(financial_year(day) for day in days)})
