"""What the fund rule reads, and the shortlists and verdicts it gives, worked out when read.

The evidence month is the last calendar month end before today. Each scheme's NAV at a month end
is its last NAV on or before it and at most 7 days older, so a month end whose own NAV is not in
yet takes the session before. The TER is AMFI's for the latest month whose file was fetched
after the month ended, the same month for every fund. Nothing here is stored.

His holdings are the folio lots in the ledger, from manual entry or a CAS import. The tax and
exit load of acting on a verdict come from the sell preview (`tax/preview.py`), which works the
sale into the financial year with every stored sell of shares and funds, so the yearly
allowance is shared. The sales the verdicts plan are worked in verdict order, each counted in
its year before the next is previewed, so two sales never spend one allowance twice.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import batched

from sqlalchemy import func, literal_column, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.cas.status import CasCheck, cas_book
from alphapulse.clock import IST
from alphapulse.funds.advice import rule
from alphapulse.funds.advice.rule import (
    PERSISTENT_DEBT,
    ROLES,
    Fund,
    Held,
    History,
    Judged,
    Leg,
    RoleList,
    SaleLot,
    SalePlan,
    When,
)
from alphapulse.funds.categories import SebiCategory, sebi_category
from alphapulse.funds.explorer import scheme_ter
from alphapulse.funds.rolling import MAX_GAP, month_end
from alphapulse.holdings.valuation import latest_navs, money
from alphapulse.ledger.rebuild import book_of, describe
from alphapulse.ledger.transactions import MONEY_LIMIT
from alphapulse.lots.engine import NOT_BLOCKING, LotBook
from alphapulse.lots.store import SchemeHolding, holdings
from alphapulse.models import (
    Account,
    AmfiTer,
    AmfiTerFile,
    AmfiTerLink,
    FundBucketChoice,
    FundGoal,
    NavSnapshot,
    Scheme,
    SchemeTaxClassification,
)
from alphapulse.models.enums import FundBucket, SchemePlan, SchemeTaxClass, TaxTerm
from alphapulse.tax.exit_loads import period_end
from alphapulse.tax.preview import (
    HORIZON_DAYS,
    Preview,
    PreviewLot,
    PreviewNotFoundError,
    PreviewRefusedError,
    RealisedItem,
    financial_year,
    preview,
)
from alphapulse.tax.setoff import YearTax

_BATCH = 500


def evidence_month(today: date) -> date:
    """The last calendar month end before today."""
    return today.replace(day=1) - timedelta(days=1)


def month_ends(as_of: date, months: int = rule.LOOKBACK_MONTHS) -> tuple[date, ...]:
    """`months` + 1 month ends ending at `as_of`, oldest first."""
    ends = [as_of]
    for _ in range(months):
        ends.append(ends[-1].replace(day=1) - timedelta(days=1))
    return tuple(reversed(ends))


def ter_month(session: Session) -> date | None:
    return session.scalar(select(func.max(AmfiTerFile.month)).where(AmfiTerFile.complete))


def _rule_categories() -> set[SebiCategory]:
    found = {category for role in ROLES.values() for category in role.categories}
    return found | set(PERSISTENT_DEBT)


def rule_schemes(session: Session) -> list[Scheme]:
    """The direct growth plans any role or quartile can read. An index fund counts only when the
    registry recognises its index.
    """
    wanted = _rule_categories()
    texts = [
        text
        for text in session.scalars(select(Scheme.category).distinct())
        if sebi_category(text) in wanted
    ]
    rows = session.scalars(
        select(Scheme).where(Scheme.category.in_(texts), Scheme.plan == SchemePlan.DIRECT)
    )
    found = []
    for scheme in rows:
        category = sebi_category(scheme.category)
        if not rule.growth_option(scheme.option, scheme.name):
            continue
        if (
            category is SebiCategory.INDEX_FUND
            and rule.tracked_index(scheme.name, category) is None
        ):
            continue
        found.append(scheme)
    return found


def _month_navs(
    session: Session, ids: Sequence[int], ends: tuple[date, ...]
) -> dict[int, dict[date, Decimal]]:
    """Each scheme's NAV at each month end: the month's last NAV, if within `MAX_GAP` of its end."""
    month = func.date_trunc("month", NavSnapshot.nav_date)
    last_week = (month + literal_column("interval '1 month'") - MAX_GAP - timedelta(days=1)).cast(
        NavSnapshot.nav_date.type
    )
    found: dict[int, dict[date, Decimal]] = {}
    for batch in batched(ids, _BATCH):
        rows = session.execute(
            select(NavSnapshot.scheme_id, NavSnapshot.nav_date, NavSnapshot.nav)
            .where(
                NavSnapshot.scheme_id.in_(batch),
                NavSnapshot.nav_date > ends[0] - timedelta(days=31),
                NavSnapshot.nav_date <= ends[-1],
                NavSnapshot.nav_date >= last_week,
            )
            .ext(distinct_on(NavSnapshot.scheme_id, month))
            .order_by(NavSnapshot.scheme_id, month, NavSnapshot.nav_date.desc())
        )
        for scheme_id, day, nav in rows:
            end = month_end(day)
            if end - day <= MAX_GAP:
                found.setdefault(scheme_id, {})[end] = nav
    return found


def _first_navs(session: Session, ids: Sequence[int]) -> dict[int, date]:
    found: dict[int, date] = {}
    for batch in batched(ids, _BATCH):
        first = (
            select(NavSnapshot.nav_date)
            .where(NavSnapshot.scheme_id == Scheme.id)
            .order_by(NavSnapshot.nav_date)
            .limit(1)
            .lateral("first")
        )
        rows = session.execute(
            select(Scheme.id, first.c.nav_date).join(first, true()).where(Scheme.id.in_(batch))
        )
        found.update({scheme_id: day for scheme_id, day in rows})
    return found


@dataclass(frozen=True)
class TerRow:
    regular_total: Decimal
    direct_total: Decimal
    line_id: int


def _ters(session: Session, ids: Sequence[int], month: date | None) -> dict[int, TerRow]:
    if month is None:
        return {}
    found: dict[int, TerRow] = {}
    for batch in batched(ids, _BATCH):
        rows = session.execute(
            select(
                AmfiTerLink.scheme_id,
                AmfiTer.regular_total,
                AmfiTer.direct_total,
                AmfiTer.line_id,
            )
            .join(AmfiTer, AmfiTer.line_id == AmfiTerLink.line_id)
            .where(AmfiTerLink.scheme_id.in_(batch), AmfiTer.month == month)
            .ext(distinct_on(AmfiTerLink.scheme_id))
            .order_by(AmfiTerLink.scheme_id, AmfiTer.ter_date.desc(), AmfiTer.line_id.desc())
        )
        found.update({row[0]: TerRow(row[1], row[2], row[3]) for row in rows})
    return found


def _tax_classes(session: Session, ids: Sequence[int]) -> dict[int, SchemeTaxClass]:
    found: dict[int, SchemeTaxClass] = {}
    for batch in batched(ids, _BATCH):
        rows = session.execute(
            select(
                SchemeTaxClassification.scheme_id,
                func.coalesce(
                    SchemeTaxClassification.override_class, SchemeTaxClassification.derived_class
                ),
            ).where(SchemeTaxClassification.scheme_id.in_(batch))
        )
        found.update({scheme_id: SchemeTaxClass(value) for scheme_id, value in rows})
    return found


@dataclass(frozen=True)
class Loaded:
    funds: dict[int, Fund]
    ters: dict[int, TerRow]


def load_funds(
    session: Session, schemes: Iterable[Scheme], ends: tuple[date, ...], month: date | None
) -> Loaded:
    by_id = {scheme.id: scheme for scheme in schemes}
    ids = sorted(by_id)
    navs = _month_navs(session, ids, ends)
    firsts = _first_navs(session, ids)
    ters = _ters(session, ids, month)
    classes = _tax_classes(session, ids)
    funds = {}
    for scheme_id in ids:
        scheme = by_id[scheme_id]
        found = navs.get(scheme_id, {})
        ter = ters.get(scheme_id)
        funds[scheme_id] = Fund(
            scheme_id=scheme_id,
            amfi_code=scheme.amfi_code,
            name=scheme.name,
            amc=scheme.amc,
            plan=scheme.plan,
            option=scheme.option,
            category=sebi_category(scheme.category),
            history=History(ends, tuple(found.get(end) for end in ends), firsts.get(scheme_id)),
            ter_pct=None
            if ter is None
            else scheme_ter(scheme.plan, ter.regular_total, ter.direct_total),
            tax_class=classes.get(scheme_id),
        )
    return Loaded(funds, ters)


@dataclass(frozen=True)
class Shortlists:
    as_of: date
    ter_month: date | None
    lists: dict[str, RoleList]


def _shortlists(
    session: Session, today: date, extra: Iterable[Scheme] = ()
) -> tuple[Shortlists, Loaded]:
    """The lists, and every fund read for them. A held plan or twin in `extra` is read too; it
    is a candidate only when it would be one anyway, since candidates are direct growth plans.
    """
    as_of = evidence_month(today)
    month = ter_month(session)
    schemes = {scheme.id: scheme for scheme in [*rule_schemes(session), *extra]}
    loaded = load_funds(session, schemes.values(), month_ends(as_of), month)
    return Shortlists(as_of, month, rule.role_lists(list(loaded.funds.values()))), loaded


def shortlists(session: Session, now: datetime) -> Shortlists:
    return _shortlists(session, now.astimezone(IST).date())[0]


# His goals and holdings.
@dataclass(frozen=True)
class Goal:
    bucket: FundBucket
    horizon_years: Decimal | None
    horizon_assumed: bool
    # The day he set the horizon, from which its years count down.
    horizon_set_on: date | None
    years_left: Decimal | None
    amount: Decimal | None
    # The medium goal's equity share by years left: judgment.
    equity_band: tuple[Decimal, Decimal] | None
    updated_at: datetime | None


def goals(session: Session, today: date) -> dict[FundBucket, Goal]:
    rows = {row.bucket: row for row in session.scalars(select(FundGoal))}
    found = {}
    for bucket in FundBucket:
        row = rows.get(bucket)
        horizon = row.horizon_years if row is not None else None
        set_on = row.horizon_set_on if row is not None else None
        assumed = horizon is None and bucket is not FundBucket.EMERGENCY
        years = horizon if horizon is not None else rule.DEFAULT_HORIZON_YEARS[bucket]
        left = rule.years_left(years, set_on, today)
        band = None
        if bucket is FundBucket.MEDIUM and left is not None:
            band = rule.medium_equity_band(left)
        found[bucket] = Goal(
            bucket=bucket,
            horizon_years=years,
            horizon_assumed=assumed,
            horizon_set_on=set_on,
            years_left=left,
            amount=row.amount if row is not None else None,
            equity_band=band,
            updated_at=row.updated_at if row is not None else None,
        )
    return found


class GoalRefusedError(ValueError):
    pass


def set_goal(
    session: Session,
    bucket: FundBucket,
    *,
    horizon_years: Decimal | None,
    amount: Decimal | None,
    now: datetime,
) -> Goal:
    """Store what he set for one goal, in the caller's transaction. Every field empty removes
    the row, so the goal takes the defaults again. A changed horizon counts down from today.
    """
    today = now.astimezone(IST).date()
    if (problem := rule.horizon_problem(bucket, horizon_years)) is not None:
        raise GoalRefusedError(problem)
    if amount is not None and not Decimal(0) < amount < MONEY_LIMIT:
        raise GoalRefusedError(f"The amount must be above zero and below {MONEY_LIMIT:,}.")
    row = session.get(FundGoal, bucket)
    if horizon_years is None and amount is None:
        if row is not None:
            session.delete(row)
    else:
        if row is None:
            row = FundGoal(bucket=bucket, updated_at=now)
            session.add(row)
        if horizon_years is None:
            row.horizon_set_on = None
        elif row.horizon_years != horizon_years or row.horizon_set_on is None:
            row.horizon_set_on = today
        row.horizon_years = horizon_years
        row.amount = amount
        row.updated_at = now
    session.flush()
    return goals(session, today)[bucket]


class HoldingNotFoundError(LookupError):
    pass


def set_bucket(
    session: Session, account_id: int, amfi_code: int, bucket: FundBucket | None, *, now: datetime
) -> None:
    """Store the goal a held scheme serves; None goes back to the assumed one."""
    scheme = session.scalars(select(Scheme).where(Scheme.amfi_code == amfi_code)).one_or_none()
    held = {h for h in holdings(session) if isinstance(h, SchemeHolding)}
    if scheme is None or SchemeHolding(account_id, scheme.id) not in held:
        raise HoldingNotFoundError(f"Account {account_id} holds no scheme {amfi_code}.")
    row = session.get(FundBucketChoice, (account_id, scheme.id))
    if bucket is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(
            FundBucketChoice(
                account_id=account_id, scheme_id=scheme.id, bucket=bucket, updated_at=now
            )
        )
    else:
        row.bucket = bucket
        row.updated_at = now
    session.flush()


@dataclass(frozen=True)
class Cost:
    """Selling on one day: the units sold, what the sale adds to the year's tax, and the exit
    load. Locked ELSS units are left out of the sale.
    """

    on: date
    units: Decimal
    locked_units: Decimal
    tax: Decimal | None
    tax_gap: str | None
    load: Decimal | None
    load_gap: str | None
    # Why the tax profile's figures are left out, when it is for another year.
    profile_note: str | None


@dataclass(frozen=True)
class Lock:
    """Locked ELSS units that unlock on one day."""

    until: date
    units: Decimal


@dataclass(frozen=True)
class HeldAdvice:
    account: Account
    scheme: Scheme
    fund: Fund
    units: Decimal
    nav: Decimal | None
    nav_date: date | None
    value: Decimal | None
    bucket: FundBucket
    bucket_assumed: bool
    years_left: Decimal | None
    judged: Judged
    when: When
    # Selling every unit free to sell today.
    now: Cost | None
    # The sales `when` plans, in date order.
    legs: tuple[Cost, ...]
    locks: tuple[Lock, ...]
    gaps: tuple[str, ...]
    # What the latest CAS import says of it; None when no statement has touched it.
    cas: CasCheck | None = None


@dataclass(frozen=True)
class Advice:
    today: date
    as_of: date
    ter_month: date | None
    goals: dict[FundBucket, Goal]
    holdings: tuple[HeldAdvice, ...]
    # The last day of the statement the latest CAS import read.
    cas_statement_date: date | None = None
    # The latest statement blocked a scheme and reaches into this financial year, so its sales
    # this year may be missing from the realised gains every tax figure counts.
    cas_sales_may_be_missing: bool = False


NO_LOAD = (
    "No exit load is entered for this scheme, so its load is not known and is not counted. Enter "
    "it from the scheme document on Portfolio, Tax."
)


def _cost(found: Preview) -> Cost:
    worked = found.worked
    reasons = worked.year.cannot_estimate
    return Cost(
        on=worked.on,
        units=sum((lot.item.match.quantity for lot in worked.sellable), Decimal(0)),
        locked_units=sum(
            (lot.item.match.quantity for lot in worked.lots if lot.locked), Decimal(0)
        ),
        tax=worked.year.sale_tax,
        tax_gap=reasons[0] if reasons else None,
        load=worked.exit_load if found.exit_load is not None else None,
        load_gap=None if found.exit_load is not None else NO_LOAD,
        profile_note=worked.year.profile_note,
    )


def _short_at_gain(lot: PreviewLot, today: date) -> date | None:
    item = lot.item
    turns = item.term.long_term_from
    if item.term.term is TaxTerm.SHORT and item.gain > 0 and turns is not None and turns > today:
        return turns
    return None


def _in_allowance(lot: PreviewLot) -> bool:
    return lot.item.rule is not None and lot.item.rule.exemption is not None


def _load_nil_on(found: Preview, lot: PreviewLot) -> date | None:
    """The day a lot paying an exit load today pays none."""
    schedule = found.exit_load
    if schedule is None or lot.load is None or lot.load.amount <= 0:
        return None
    last = schedule.tiers[-1]
    return period_end(lot.item.match.acquired_on, last.within, schedule.unit) + timedelta(days=1)


def _later_days(found: Preview, today: date) -> list[date]:
    """The days the cost of selling every unit can change: when the last short-term lot at a gain
    turns long-term, when the exit load reaches nil, and the next financial year's start.
    """
    sellable = found.worked.sellable
    long_term = max(
        (day for lot in sellable if (day := _short_at_gain(lot, today)) is not None), default=None
    )
    nil = max(
        (day for lot in sellable if (day := _load_nil_on(found, lot)) is not None), default=None
    )
    last = today + timedelta(days=HORIZON_DAYS)
    days = {long_term, nil, rule.next_allowance(today)}
    return sorted(day for day in days if day is not None and today < day <= last)


def _exempt(tax: YearTax) -> Decimal:
    """The yearly allowance a year's gains take, after loss set-off."""
    return sum(
        (line.exemption_used for line in tax.charges if line.charge.exemption is not None),
        Decimal(0),
    )


def _sheltered(found: Preview) -> Decimal:
    """What the sale takes of its year's allowance beyond the year without it, which counts the
    sales already planned in that year; nothing when the year's tax is not known.
    """
    year = found.worked.year
    if year.cannot_estimate:
        return Decimal(0)
    return max(Decimal(0), _exempt(year.with_sale) - _exempt(year.without_sale))


def _leg(found: Preview, today: date, room: Decimal | None) -> Leg:
    """`room` is what this year's allowance has left for the leg; next year's counts only when
    it takes more of the leg's gain than that, after the sales already planned in its year.
    """
    worked = found.worked
    sellable = worked.sellable
    return Leg(
        on=worked.on,
        units=sum((lot.item.match.quantity for lot in sellable), Decimal(0)),
        tax=worked.year.sale_tax,
        load=worked.exit_load if found.exit_load is not None else None,
        turned_long_term=any(
            lot.item.term.term is TaxTerm.LONG
            and lot.item.gain > 0
            and lot.item.term.long_term_from is not None
            and lot.item.term.long_term_from > today
            for lot in sellable
        ),
        next_allowance=financial_year(worked.on) > financial_year(today)
        and room is not None
        and _sheltered(found) > room,
    )


def _allowance_left(found: Preview) -> Decimal | None:
    """What is left of the sale's financial year's allowance without the sale, after loss
    set-off, as the tax preview works the year; None when none applies or it is unknown."""
    worked = found.worked
    exemption = next(
        (
            lot.item.rule.exemption
            for lot in worked.sellable
            if lot.item.rule is not None and lot.item.rule.exemption is not None
        ),
        None,
    )
    year = worked.year.without_sale
    if exemption is None or worked.exemption.unknown is not None or year.cannot_estimate:
        return None
    return max(Decimal(0), exemption - _exempt(year))


def _unabsorbed(found: Preview) -> Decimal:
    """The losses of the sale's year, carried in or realised, that its gains without the sale
    leave unabsorbed: a first leg's gain can take that much more at no tax."""
    year = found.worked.year
    if year.cannot_estimate:
        return Decimal(0)
    return sum((line.carried_forward for line in year.without_sale.losses), Decimal(0))


def _spend(realised: dict[int, list[RealisedItem]], found: Preview) -> None:
    """Count a planned sale in its financial year, so the sales planned after it share what is
    left of the allowance.
    """
    year = financial_year(found.worked.on)
    realised.setdefault(year, []).extend(
        RealisedItem(found.account, found.target, found.tax_class, lot.item)
        for lot in found.worked.sellable
    )


def _held_books(session: Session) -> list[tuple[SchemeHolding, LotBook, Decimal]]:
    found = []
    for holding in holdings(session):
        if not isinstance(holding, SchemeHolding):
            continue
        book = book_of(session, holding)
        units = sum((lot.remaining_quantity for lot in book.lots), Decimal(0))
        if units > 0 or any(i.kind not in NOT_BLOCKING for i in book.issues):
            found.append((holding, book, units))
    return found


def _twins(
    session: Session, held: Sequence[Scheme], ters: dict[int, TerRow]
) -> dict[int, list[Scheme]]:
    """Each held regular plan's direct plans of the same AMC on its AMFI TER line, best first:
    for a growth plan, only growth plans; for a payout plan, growth plans and then the plans of
    its own option. The rule then takes the first that is live and fit.
    """
    regular = [s for s in held if s.plan is SchemePlan.REGULAR and s.id in ters]
    if not regular:
        return {}
    lines = {ters[s.id].line_id for s in regular}
    rows = session.execute(
        select(AmfiTerLink.line_id, Scheme)
        .join(Scheme, Scheme.id == AmfiTerLink.scheme_id)
        .where(AmfiTerLink.line_id.in_(lines), Scheme.plan == SchemePlan.DIRECT)
        .order_by(Scheme.amfi_code)
    )
    by_line: dict[int, list[Scheme]] = {}
    for line_id, scheme in rows:
        by_line.setdefault(line_id, []).append(scheme)
    found = {}
    for scheme in regular:
        same = [s for s in by_line.get(ters[scheme.id].line_id, []) if s.amc == scheme.amc]
        growth = [s for s in same if rule.growth_option(s.option, s.name)]
        if rule.growth_option(scheme.option, scheme.name):
            found[scheme.id] = growth
        else:
            option = (scheme.option or "").strip().casefold()
            own = [s for s in same if option and (s.option or "").strip().casefold() == option]
            found[scheme.id] = [*growth, *own]
    return found


def _preview(
    session: Session,
    holding: SchemeHolding,
    scheme: Scheme,
    units: Decimal,
    on: date | None,
    now: datetime,
    realised: dict[int, list[RealisedItem]],
    after: Decimal = Decimal(0),
) -> Preview:
    return preview(
        session,
        account_id=holding.account_id,
        target_key=str(scheme.amfi_code),
        quantity=units,
        sale_date=on,
        price=None,
        now=now,
        realised=realised,
        after=after,
    )


@dataclass(frozen=True)
class _Row:
    holding: SchemeHolding
    book: LotBook
    units: Decimal
    held: Held
    assumed: bool
    issues: tuple[str, ...]
    cas: CasCheck | None


@dataclass(frozen=True)
class _Plan:
    when: When
    now: Cost | None = None
    legs: tuple[Cost, ...] = ()


def _candidates(
    session: Session,
    row: _Row,
    scheme: Scheme,
    full: Preview,
    free: Decimal,
    now: datetime,
    realised: dict[int, list[RealisedItem]],
) -> list[tuple[SalePlan, tuple[Preview, ...]]]:
    """The sales to choose among, each priced by the tax preview: every unit free to sell today;
    the same units on each day their cost can change; and for each such day, the oldest units
    that add no tax or load today beyond selling them then (units at a loss, long-term units
    whose gain fits what is left of this year's allowance and of the losses, and units taxed the
    same on both days) with the rest on that day, at each size the sizing rules give.
    """
    today = now.astimezone(IST).date()
    left = _allowance_left(full)
    found: list[tuple[SalePlan, tuple[Preview, ...]]] = [
        (SalePlan((_leg(full, today, left),)), (full,))
    ]

    def priced(*legs: tuple[Decimal, date | None, Decimal]) -> tuple[Preview, ...] | None:
        # A leg after the first counts the earlier legs in its year, in a copy of the cache. A
        # preview reads its own year into the copy first, so a spent year is never only planned.
        trial = {year: list(items) for year, items in realised.items()}
        previews: list[Preview] = []
        try:
            for units, on, after in legs:
                if previews:
                    _spend(trial, previews[-1])
                previews.append(
                    _preview(session, row.holding, scheme, units, on, now, trial, after)
                )
        except (PreviewRefusedError, PreviewNotFoundError):
            return None
        spent = {financial_year(p.worked.on) for p in previews[:-1]}
        for year, items in trial.items():
            if year not in realised and year not in spent:
                # A year only read from the ledger, which the cache can keep.
                realised[year] = items
        room, priced_legs = left, []
        for p in previews:
            priced_legs.append(_leg(p, today, room))
            if room is not None and financial_year(p.worked.on) == financial_year(today):
                room = max(Decimal(0), room - _sheltered(p))
        found.append((SalePlan(tuple(priced_legs)), tuple(previews)))
        return tuple(previews)

    for day in _later_days(full, today):
        later = priced((free, day, Decimal(0)))
        if later is None:
            continue
        then = {lot.item.match.lot: lot.item for lot in later[0].worked.sellable}
        # On a day in this financial year, or in one whose allowance is spent, a long-term gain
        # finds no allowance it lacks today.
        no_new_allowance = financial_year(day) == financial_year(today) or (
            _allowance_left(later[0]) == 0
        )
        lots = []
        for lot in full.worked.sellable:
            on_day = then.get(lot.item.match.lot)
            lots.append(
                SaleLot(
                    lot.item.match.quantity,
                    lot.item.gain,
                    _in_allowance(lot),
                    load_falls=lot.item.exit_load
                    > (on_day.exit_load if on_day is not None else Decimal(0)),
                    same_later=on_day is not None
                    and on_day.rule is not None
                    and on_day.rule == lot.item.rule
                    and on_day.term.term is lot.item.term.term
                    and (not _in_allowance(lot) or no_new_allowance),
                )
            )
        for first in rule.first_legs(lots, left or Decimal(0), _unabsorbed(full)):
            if 0 < first < free:
                priced((first, None, Decimal(0)), (free - first, day, first))
    return found


def _plan(
    session: Session,
    row: _Row,
    scheme: Scheme,
    verdict: Judged,
    now: datetime,
    realised: dict[int, list[RealisedItem]],
    gaps: list[str],
) -> _Plan:
    """When to act on a verdict and what it costs, choosing among candidate sales priced by the
    tax preview. Each sale the plan makes is counted in its year in `realised`.
    """
    today = now.astimezone(IST).date()
    held = row.held
    if verdict.verdict not in rule.SELLS or row.units <= 0:
        return _Plan(rule.when(verdict, held, None, today, held.years_left))
    try:
        full = _preview(session, row.holding, scheme, row.units, None, now, realised)
    except (PreviewRefusedError, PreviewNotFoundError) as error:
        gaps.append(str(error))
        return _Plan(rule.when(verdict, held, None, today, held.years_left))
    # Locked ELSS units are the newest, so the units free today are the oldest; every candidate
    # sells only those, and the locked units keep their unlock dates.
    free = sum((lot.item.match.quantity for lot in full.worked.sellable), Decimal(0))
    if free <= 0:
        unlock = min(
            (lot.locked_until for lot in full.worked.lots if lot.locked_until), default=None
        )
        timing = rule.when(verdict, held, [], today, held.years_left, locked_until=unlock)
        return _Plan(timing, now=_cost(full))
    candidates = _candidates(session, row, scheme, full, free, now, realised)
    timing = rule.when(
        verdict,
        held,
        [plan for plan, _ in candidates],
        today,
        held.years_left,
        held_units=row.units,
    )
    chosen = next((previews for plan, previews in candidates if plan is timing.plan), ())
    for found in chosen:
        _spend(realised, found)
    return _Plan(timing, now=_cost(full), legs=tuple(_cost(found) for found in chosen))


def _locks(book: LotBook, today: date) -> tuple[Lock, ...]:
    units: dict[date, Decimal] = {}
    for lot in book.lots:
        if lot.remaining_quantity > 0 and lot.locked_until is not None and lot.locked_until > today:
            units[lot.locked_until] = (
                units.get(lot.locked_until, Decimal(0)) + lot.remaining_quantity
            )
    return tuple(Lock(day, units[day]) for day in sorted(units))


def advice(session: Session, now: datetime) -> Advice:
    today = now.astimezone(IST).date()
    books = _held_books(session)
    held_schemes = {h.scheme_id: session.get_one(Scheme, h.scheme_id) for h, _, _ in books}
    # The TER rows of held regular plans name their direct twins; read those first.
    month = ter_month(session)
    twins = _twins(session, list(held_schemes.values()), _ters(session, list(held_schemes), month))
    extra = [*held_schemes.values(), *(s for found in twins.values() for s in found)]
    lists, loaded = _shortlists(session, today, extra)
    pool = list(loaded.funds.values())
    the_goals = goals(session, today)
    choices = {
        (row.account_id, row.scheme_id): row.bucket
        for row in session.scalars(select(FundBucketChoice))
    }
    prices = latest_navs(session, list(held_schemes), today)
    statements = cas_book(session, [(h.account_id, h.scheme_id) for h, _, _ in books])

    rows: list[_Row] = []
    for holding, book, units in books:
        fund = loaded.funds[holding.scheme_id]
        chosen = choices.get((holding.account_id, holding.scheme_id))
        bucket = chosen or rule.default_bucket(fund.category)
        price = prices.get(holding.scheme_id)
        ter = loaded.ters.get(holding.scheme_id)
        twin = next(
            (
                loaded.funds[s.id]
                for s in twins.get(holding.scheme_id, [])
                if loaded.funds[s.id].history.live and not loaded.funds[s.id].junk
            ),
            None,
        )
        issues = tuple(describe(i, book) for i in book.issues if i.kind not in NOT_BLOCKING)
        cas = statements.check(holding.account_id, holding.scheme_id)
        held = Held(
            account_id=holding.account_id,
            fund=fund,
            bucket=bucket,
            years_left=the_goals[bucket].years_left,
            value=money(units * price.value) if price is not None else Decimal(0),
            direct_twin=twin,
            regular_less_direct_pct=ter.regular_total - ter.direct_total
            if ter is not None and fund.plan is SchemePlan.REGULAR
            else None,
            lots_ok=not issues,
            cas_ok=cas is None or cas.reconciled,
        )
        rows.append(_Row(holding, book, units, held, chosen is None, issues, cas))
    judged = rule.judge_all([row.held for row in rows], pool, lists.lists)
    order = sorted(range(len(rows)), key=lambda i: rule.VERDICT_ORDER.index(judged[i].verdict))
    realised: dict[int, list[RealisedItem]] = {}
    found = []
    for i in order:
        row, verdict = rows[i], judged[i]
        held = row.held
        scheme = held_schemes[row.holding.scheme_id]
        price = prices.get(row.holding.scheme_id)
        gaps = list(row.issues)
        plan = _plan(session, row, scheme, verdict, now, realised, gaps)
        found.append(
            HeldAdvice(
                account=session.get_one(Account, row.holding.account_id),
                scheme=scheme,
                fund=held.fund,
                units=row.units,
                nav=price.value if price is not None else None,
                nav_date=price.day if price is not None else None,
                value=held.value if price is not None else None,
                bucket=held.bucket,
                bucket_assumed=row.assumed,
                years_left=held.years_left,
                judged=verdict,
                when=plan.when,
                now=plan.now,
                legs=plan.legs,
                locks=_locks(row.book, today),
                gaps=tuple(gaps),
                cas=row.cas,
            )
        )
    return Advice(
        today=today,
        as_of=lists.as_of,
        ter_month=lists.ter_month,
        goals=the_goals,
        holdings=tuple(found),
        cas_statement_date=statements.statement_date,
        cas_sales_may_be_missing=statements.blocked
        and statements.statement_date is not None
        and financial_year(statements.statement_date) >= financial_year(today),
    )
