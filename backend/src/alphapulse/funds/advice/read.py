"""What the fund rule reads, and the shortlists and verdicts it gives, worked out when read.

The evidence month is the last calendar month end before today. Each scheme's NAV at a month end
is its last NAV on or before it and at most 7 days older, so a month end whose own NAV is not in
yet takes the session before. The TER is AMFI's for the latest month whose file was fetched
after the month ended, the same month for every fund. Nothing here is stored.

His holdings are the folio lots in the ledger, from manual entry or a CAS import. The tax and
exit load of acting on a verdict come from the sell preview (`tax/preview.py`), which works the
sale into the financial year with every stored sell of shares and funds, so the yearly
allowance is shared.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import batched

from sqlalchemy import func, literal_column, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.funds.advice import rule
from alphapulse.funds.advice.rule import (
    PERSISTENT_DEBT,
    ROLES,
    Fund,
    FundReason,
    FundVerdict,
    Held,
    History,
    Judged,
    RoleList,
    SaleFacts,
    When,
    WhenKind,
)
from alphapulse.funds.categories import SebiCategory, sebi_category
from alphapulse.funds.explorer import scheme_ter
from alphapulse.funds.rolling import MAX_GAP, month_end, pays_out
from alphapulse.holdings.valuation import latest_navs, money
from alphapulse.ledger.rebuild import book_of, describe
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
from alphapulse.models.enums import (
    FundBucket,
    SchemePlan,
    SchemeTaxClass,
    TaxAssetClass,
    TaxTerm,
)
from alphapulse.tax.preview import (
    HORIZON_DAYS,
    Preview,
    PreviewNotFoundError,
    PreviewRefusedError,
    RealisedItem,
    preview,
)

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
        if pays_out(scheme.option):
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
    amount: Decimal | None
    equity_share_pct: Decimal | None
    # The medium goal's band by years left, judgment, when no share is set.
    equity_band: tuple[Decimal, Decimal] | None
    updated_at: datetime | None


def goals(session: Session) -> dict[FundBucket, Goal]:
    rows = {row.bucket: row for row in session.scalars(select(FundGoal))}
    found = {}
    for bucket in FundBucket:
        row = rows.get(bucket)
        horizon = row.horizon_years if row is not None else None
        assumed = horizon is None and bucket is not FundBucket.EMERGENCY
        years = horizon if horizon is not None else rule.DEFAULT_HORIZON_YEARS[bucket]
        share = row.equity_share_pct if row is not None else None
        band = None
        if bucket is FundBucket.MEDIUM and share is None and years is not None:
            band = rule.medium_equity_band(years)
        found[bucket] = Goal(
            bucket=bucket,
            horizon_years=years,
            horizon_assumed=assumed,
            amount=row.amount if row is not None else None,
            equity_share_pct=share,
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
    equity_share_pct: Decimal | None,
    now: datetime,
) -> Goal:
    """Store what he set for one goal, in the caller's transaction. Every field empty removes
    the row, so the goal takes the defaults again.
    """
    if (problem := rule.horizon_problem(bucket, horizon_years)) is not None:
        raise GoalRefusedError(problem)
    if amount is not None and amount <= 0:
        raise GoalRefusedError("The amount must be above zero.")
    if equity_share_pct is not None and not Decimal(0) <= equity_share_pct <= Decimal(100):
        raise GoalRefusedError("The equity share is a percent from 0 to 100.")
    row = session.get(FundGoal, bucket)
    if horizon_years is None and amount is None and equity_share_pct is None:
        if row is not None:
            session.delete(row)
    else:
        if row is None:
            row = FundGoal(bucket=bucket, updated_at=now)
            session.add(row)
        row.horizon_years = horizon_years
        row.amount = amount
        row.equity_share_pct = equity_share_pct
        row.updated_at = now
    session.flush()
    return goals(session)[bucket]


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
    """Selling every unit on one day: what it adds to the year's tax and the exit load."""

    on: date
    tax: Decimal | None
    tax_gap: str | None
    load: Decimal | None
    load_gap: str | None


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
    now: Cost | None
    then: Cost | None
    # The day the last locked ELSS lot unlocks.
    unlocks_on: date | None
    gaps: tuple[str, ...]


@dataclass(frozen=True)
class Advice:
    today: date
    as_of: date
    ter_month: date | None
    goals: dict[FundBucket, Goal]
    holdings: tuple[HeldAdvice, ...]


NO_LOAD = (
    "No exit load is entered for this scheme, so its load is not counted. Enter it from the "
    "scheme document on Portfolio, Tax."
)


def _cost(found: Preview) -> Cost:
    worked = found.worked
    reasons = worked.year.cannot_estimate
    return Cost(
        on=worked.on,
        tax=worked.year.sale_tax,
        tax_gap=reasons[0] if reasons else None,
        load=worked.exit_load if found.exit_load is not None else None,
        load_gap=None if found.exit_load is not None else NO_LOAD,
    )


def _facts(found: Preview) -> SaleFacts:
    worked = found.worked
    locked = [lot.locked_until for lot in worked.lots if lot.locked and lot.locked_until]
    long_term = [
        lot.item.term.long_term_from
        for lot in worked.sellable
        if lot.item.term.term is TaxTerm.SHORT
        and lot.item.term.long_term_from is not None
        and lot.item.gain > 0
    ]
    load_changes = [
        lot.load.applied.changes_on
        for lot in worked.sellable
        if lot.load is not None and lot.load.amount > 0 and lot.load.applied.changes_on is not None
    ]
    cost = _cost(found)
    return SaleFacts(
        tax_now=cost.tax,
        load_now=cost.load,
        unlocks_on=max(locked, default=None),
        long_term_on=max(long_term, default=None),
        load_changes_on=max(load_changes, default=None),
        equity_taxed=found.tax_class.asset_class is TaxAssetClass.EQUITY_ORIENTED_FUND,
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


def _twins(session: Session, held: Sequence[Scheme], ters: dict[int, TerRow]) -> dict[int, Scheme]:
    """Each held regular plan's direct plan of the same option, through AMFI's TER line."""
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
        same = [
            s
            for s in by_line.get(ters[scheme.id].line_id, [])
            if pays_out(s.option) == pays_out(scheme.option)
        ]
        if same:
            found[scheme.id] = same[0]
    return found


def advice(session: Session, now: datetime) -> Advice:
    today = now.astimezone(IST).date()
    books = _held_books(session)
    held_schemes = {h.scheme_id: session.get_one(Scheme, h.scheme_id) for h, _, _ in books}
    # The TER rows of held regular plans name their direct twins; read those first.
    month = ter_month(session)
    twins = _twins(session, list(held_schemes.values()), _ters(session, list(held_schemes), month))
    lists, loaded = _shortlists(session, today, [*held_schemes.values(), *twins.values()])
    pool = list(loaded.funds.values())
    the_goals = goals(session)
    choices = {
        (row.account_id, row.scheme_id): row.bucket
        for row in session.scalars(select(FundBucketChoice))
    }
    prices = latest_navs(session, list(held_schemes), today)

    rows: list[tuple[SchemeHolding, LotBook, Decimal, Held, bool]] = []
    for holding, book, units in books:
        fund = loaded.funds[holding.scheme_id]
        chosen = choices.get((holding.account_id, holding.scheme_id))
        bucket = chosen or rule.default_bucket(fund.category)
        price = prices.get(holding.scheme_id)
        twin = twins.get(holding.scheme_id)
        ter = loaded.ters.get(holding.scheme_id)
        rows.append(
            (
                holding,
                book,
                units,
                Held(
                    account_id=holding.account_id,
                    fund=fund,
                    bucket=bucket,
                    years_left=the_goals[bucket].horizon_years,
                    value=money(units * price.value) if price is not None else Decimal(0),
                    direct_twin=loaded.funds.get(twin.id) if twin is not None else None,
                    regular_less_direct_pct=ter.regular_total - ter.direct_total
                    if ter is not None and fund.plan is SchemePlan.REGULAR
                    else None,
                ),
                chosen is None,
            )
        )
    judged = rule.judge_all([row[3] for row in rows], pool, lists.lists)
    realised: dict[int, list[RealisedItem]] = {}
    found = []
    for (holding, book, units, held, assumed), verdict in zip(rows, judged, strict=True):
        account = session.get_one(Account, holding.account_id)
        scheme = held_schemes[holding.scheme_id]
        price = prices.get(holding.scheme_id)
        issues = [describe(i, book) for i in book.issues if i.kind not in NOT_BLOCKING]
        gaps: list[str] = []
        if issues:
            verdict = Judged(FundVerdict.WITHHELD, FundReason.LOTS_DO_NOT_ADD_UP)
            gaps.extend(issues)
        locks = [lot.locked_until for lot in book.lots if lot.remaining_quantity > 0]
        unlocks_on = max((day for day in locks if day is not None and day > today), default=None)
        cost_now = cost_then = None
        facts = None
        if verdict.verdict in rule.SELLS and units > 0:
            try:
                previewed = preview(
                    session,
                    account_id=holding.account_id,
                    target_key=str(scheme.amfi_code),
                    quantity=units,
                    sale_date=None,
                    price=None,
                    now=now,
                    realised=realised,
                )
            except (PreviewRefusedError, PreviewNotFoundError) as error:
                gaps.append(str(error))
            else:
                facts = _facts(previewed)
                cost_now = _cost(previewed)
        timing = rule.when(verdict, held, facts, today, held.years_left)
        if verdict.verdict in rule.SELLS and facts is None:
            timing = When(WhenKind.TAX_UNKNOWN)
        if (
            timing.on is not None
            and timing.kind in (WhenKind.AFTER, WhenKind.NEXT_ALLOWANCE)
            and timing.on <= today + timedelta(days=HORIZON_DAYS)
        ):
            try:
                cost_then = _cost(
                    preview(
                        session,
                        account_id=holding.account_id,
                        target_key=str(scheme.amfi_code),
                        quantity=units,
                        sale_date=timing.on,
                        price=None,
                        now=now,
                        realised=realised,
                    )
                )
            except (PreviewRefusedError, PreviewNotFoundError) as error:
                gaps.append(str(error))
        found.append(
            HeldAdvice(
                account=account,
                scheme=scheme,
                fund=held.fund,
                units=units,
                nav=price.value if price is not None else None,
                nav_date=price.day if price is not None else None,
                value=held.value if price is not None else None,
                bucket=held.bucket,
                bucket_assumed=assumed,
                years_left=held.years_left,
                judged=verdict,
                when=timing,
                now=cost_now,
                then=cost_then,
                unlocks_on=unlocks_on,
                gaps=tuple(gaps),
            )
        )
    return Advice(
        today=today,
        as_of=lists.as_of,
        ter_month=lists.ter_month,
        goals=the_goals,
        holdings=tuple(found),
    )
