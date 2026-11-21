"""The sell preview and the realised gains of a financial year, computed when read and never
stored. Nothing here sells, delays a sale or suggests one: it only shows what a sale Kushagra
describes would cost in tax under the stored rules.

Lots. The preview adds the sale to the holding's ledger as one more disposal and replays it
through the lot engine, so FIFO and the shares of cost and proceeds are the engine's, with its
cumulative rounding, exactly as if the sale had been entered. Proceeds are the quantity times
the price, rounded half to even to 4 places, before any sale charges.

Rule. Each lot's term and rule come from `choose_rule` for the holding's tax asset class and
the two dates. A scheme's class counts only once Kushagra has confirmed it with an override in
Settings: a class read from the SEBI category alone can be wrong (a fund investing abroad under
an equity category), so it is unconfirmed and its lots cannot be estimated. A listed share lot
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

Waiting. For each short-term lot that turns long-term within 60 days, the same sale at the
same price is worked again on its first long-term date, and the difference in total tax is
shown, with the exit load of that date. The price is held constant; prices move.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.lots import TaxClass, Term, origin_names, tax_class_of, term_of
from alphapulse.holdings.valuation import (
    Price,
    PriceKind,
    holdings,
    latest_closes,
    latest_navs,
    money,
)
from alphapulse.ledger.rebuild import NOT_BLOCKING, book_of, day_text, describe
from alphapulse.lots.engine import (
    PRICE_PLACES,
    QUANTITY_PLACES,
    Disposal,
    LotBook,
    Match,
    Origin,
    TransactionId,
)
from alphapulse.lots.periods import months_held
from alphapulse.lots.store import Holding, InstrumentHolding, SchemeHolding, stored_lots
from alphapulse.models import Account, Instrument, Scheme, SchemeTaxClassification, Transaction
from alphapulse.models.enums import SchemeTaxClass, TaxAssetClass, TaxTerm
from alphapulse.tax.estimate import Estimate, Taxed, estimate, indexation_reason
from alphapulse.tax.exit_loads import Applied, Schedule, applied, load_amount, schedule_of
from alphapulse.tax.profile import TaxProfile, tax_profile
from alphapulse.tax.rules import Rule, stored_rules

# Transaction ids start at 1, so the previewed sale cannot collide with a stored one.
PREVIEW_SALE = TransactionId(0)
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


def _class_name(value: SchemeTaxClass | TaxAssetClass) -> str:
    return value.value.replace("_", " ")


def confirmed_class(session: Session, target: Instrument | Scheme) -> TaxClass:
    """The tax asset class to choose rules for, refusing a scheme class not yet confirmed."""
    found = tax_class_of(session, target)
    if not isinstance(target, Scheme) or found.asset_class is None:
        return found
    row = session.get_one(SchemeTaxClassification, target.id)
    if row.override_class is None:
        return TaxClass(
            None,
            f"The scheme's tax class, {_class_name(row.derived_class)}, comes from its SEBI "
            f"category ({row.basis}) and is not confirmed. Confirm it with Set class in "
            "Settings, Scheme tax classes.",
        )
    return found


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


def realised_items(session: Session, rules: Sequence[Rule], year: int) -> list[RealisedItem]:
    """Every stored sell's matches in the financial year, oldest sale first."""
    start, before = year_bounds(year)
    found = []
    for holding in holdings(session):
        book = book_of(session, holding)
        matches = [m for m in book.matches if start <= m.sold_on < before]
        if not matches:
            continue
        target = _target_of(session, holding)
        tax_class = confirmed_class(session, target)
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
        f"The profile's realised gains are for FY {profile.financial_year}-"
        f"{(profile.financial_year + 1) % 100:02d}, not FY {year}-{(year + 1) % 100:02d}, so "
        "they are left out."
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
    estimate: Estimate
    exemption: ExemptionUsed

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


def _fits(value: Decimal, places: int) -> bool:
    return value.is_finite() and value == round(value, places)


def _units(quantity: Decimal) -> str:
    return f"{quantity.normalize():f}"


def _holding(session: Session, account: Account, target: Instrument | Scheme) -> Holding:
    holding: Holding
    if isinstance(target, Instrument):
        holding = InstrumentHolding(account.id, target.id)
        traded = Transaction.instrument_id == target.id
    else:
        holding = SchemeHolding(account.id, target.id)
        traded = Transaction.scheme_id == target.id
    exists = session.scalar(
        select(Transaction.id).where(Transaction.account_id == account.id, traded).limit(1)
    )
    if exists is None:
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


def _check_quantity(target: Instrument | Scheme, quantity: Decimal, held: Decimal) -> None:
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


def preview(
    session: Session,
    *,
    account_id: int,
    target_key: str,
    quantity: Decimal,
    sale_date: date | None,
    price: Decimal | None,
    now: datetime,
) -> Preview:
    today = now.astimezone(IST).date()
    on = sale_date or today
    if on < today:
        raise PreviewRefusedError(
            f"A preview is for a sale from today, {day_text(today)}. A past sale is entered on "
            "the Import screen."
        )
    if on > today + timedelta(days=HORIZON_DAYS):
        raise PreviewRefusedError(f"A preview reaches at most {HORIZON_DAYS} days ahead.")
    account = session.get(Account, account_id)
    if account is None:
        raise PreviewNotFoundError(f"No account has id {account_id}.")
    target = _find_target(session, target_key)
    holding = _holding(session, account, target)

    book = book_of(session, holding)
    issues = [describe(i, book) for i in book.issues if i.kind not in NOT_BLOCKING]
    if issues:
        raise PreviewRefusedError(
            "The holding's lots do not add up, so its tax preview is off until the ledger is "
            f"fixed. {' '.join(issues)}"
        )
    held = sum((lot.remaining_quantity for lot in book.lots if lot.acquired_on <= on), Decimal(0))
    _check_quantity(target, quantity, held)
    picked = _price(session, target, price, today)
    proceeds = money(quantity * picked.value)

    rules = stored_rules(session)
    profile, updated_at = tax_profile(session)
    tax_class = confirmed_class(session, target)
    names = origin_names(session, list(book.lots))
    stt = {origin: row.stt_paid for origin, row in stored_lots(session, holding, book).items()}
    schedule = schedule_of(session, target.id) if isinstance(target, Scheme) else None
    years: dict[int, ExemptionUsed] = {}

    def used_in(year: int) -> ExemptionUsed:
        if year not in years:
            years[year] = exemption_used(profile, year, realised_items(session, rules, year))
        return years[year]

    def work(day: date) -> Worked:
        sale = Disposal(PREVIEW_SALE, day, quantity, proceeds)
        replayed = book_of(session, holding, extra=[sale])
        return _work(replayed, day, names, stt, tax_class, rules, profile, used_in, schedule)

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
    used_in: Callable[[int], ExemptionUsed],
    schedule: Schedule | None,
) -> Worked:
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
    used = used_in(financial_year(day))
    figures = estimate(
        [lot.item.taxed() for lot in lots if not lot.locked], profile, used.used, used.unknown
    )
    return Worked(day, tuple(lots), figures, used)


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
        total_now = now.estimate.total if now.estimate.complete else None
        total_then = then.estimate.total if then.estimate.complete else None
        reason = None
        change = None
        if total_now is not None and total_then is not None:
            change = total_then - total_now
        else:
            missing = now if total_now is None else then
            reason = missing.estimate.cannot_estimate[0]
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
    estimate: Estimate
    exemption: ExemptionUsed
    profile: TaxProfile
    profile_updated_at: datetime


def realised_year(session: Session, year: int) -> RealisedYear:
    """Gains from stored sells in the financial year, by asset class and term, with their tax
    estimated as a preview's is, after what the profile says was realised elsewhere.
    """
    rules = stored_rules(session)
    profile, updated_at = tax_profile(session)
    items = realised_items(session, rules, year)
    from_profile, note = _profile_part(profile, year)
    before_sells = ExemptionUsed(year, from_profile, note, Decimal(0), 0, None)
    figures = estimate([r.item.taxed() for r in items], profile, before_sells.used)
    groups: dict[tuple[TaxAssetClass | None, TaxTerm | None], list[Decimal]] = {}
    for r in items:
        groups.setdefault((r.tax_class.asset_class, r.item.term.term), []).append(r.item.gain)
    order = {klass: index for index, klass in enumerate(TaxAssetClass)}
    start, before = year_bounds(year)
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
        estimate=figures,
        exemption=exemption_used(profile, year, items),
        profile=profile,
        profile_updated_at=updated_at,
    )
