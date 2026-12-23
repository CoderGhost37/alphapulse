"""The stored monthly fund picks plan: the `picks_plan` job that builds it, the read behind
`GET /api/picks/today`, and the tick that marks a step placed.

Which plan is current. The newest plan by `built_at`, while its month is the current fund month.
A plan for an older month is never shown: the job builds the new month's plan as soon as the
data allows. When only the month file's hash or `plan.RULE` changed, the plan is replaced only
while untouched, with no step ticked and none that Groww shows done, and never when he stated
its cash: the job cannot know that money. A plan that stays is read from its own lines, and the
read says the list changed after it was built. A new plan never carries ticks over. The build,
the rebuild and the tick take one advisory lock, so a tick never lands on a plan that a build is
replacing.

A rebuild is his: he states the money waiting in Groww, which Groww's api does not give, and the
plan counts it with his stocks.

The tax of the sales is worked once, as the plan is built, and never again: after his first
sale Groww's quantity and the lots disagree until he uploads the trades, so a later estimate
would refuse or come out low.
"""

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import BrokerBook, broker_book
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar import Calendar
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import (
    CorporateAction,
    ListedActionSnapshot,
    PicksPlan,
    PicksPlanLine,
    ProviderStatus,
)
from alphapulse.models.enums import CorporateActionType, ListedAction, PlanAction, Provider
from alphapulse.picks import method, plan, read
from alphapulse.picks.method import Advice, Budget, Consensus, Month
from alphapulse.picks.plan import Costs, Groww, Line, PlanWaiting
from alphapulse.tax.plan import PlannedSale, plan_tax

LINE_FIELDS = tuple(Line.__dataclass_fields__)
SHARE_COUNT_ACTIONS = (CorporateActionType.SPLIT, CorporateActionType.BONUS)
# Money he states, in rupees with at most two decimal places. Twelve whole digits leave room in
# `Money`'s fourteen for the stocks it is added to.
CASH_PATTERN = r"^[0-9]{1,12}(\.[0-9]{1,2})?$"
_LOCK_KEY = int.from_bytes(
    hashlib.blake2b(b"alphapulse.picks_plan", digest_size=8).digest(), "big", signed=True
)


def _lock(session: Session) -> None:
    """Held to the end of the caller's transaction, before anything reads which plan is current."""
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))


class PlanNotCurrentError(LookupError):
    pass


class PlanLineNotFoundError(LookupError):
    pass


class PlanLineNotSizedError(ValueError):
    pass


class RebuildRefusal(StrEnum):
    """Why a rebuild he asked for built nothing, besides a data wait."""

    NO_FUND_LIST = "no_fund_list"
    # He ticked a step after Groww's latest sync, so Groww's shares are older than a trade he
    # placed, and the cash he copies now would count that money a second time.
    TICK_AFTER_SYNC = "tick_after_sync"
    # The plan he confirmed is not the current one.
    PLAN_CHANGED = "plan_changed"


@dataclass(frozen=True)
class LateTick:
    """The newest tick on any plan's step that is later than Groww's latest sync."""

    name: str
    placed_at: datetime
    synced_at: datetime


@dataclass(frozen=True)
class Built:
    """What a build did: the new plan's id and rows written, or why it built none."""

    plan_id: int | None
    rows: int
    waiting: PlanWaiting | None
    # The stocks a wait is about, for a split being applied.
    waiting_for: tuple[str, ...] = ()
    # Set when a current plan stands and nothing needed replacing.
    current: int | None = None
    # Why a rebuild built nothing, when it is not a data wait.
    refused: RebuildRefusal | None = None
    late_tick: LateTick | None = None


@dataclass(frozen=True)
class _Live:
    month: Month
    consensus: Consensus
    broker: BrokerBook | None
    book: read.StockBook
    context: read.Context
    advice: Advice


def _live(
    session: Session,
    month: Month,
    now: datetime,
    cash: Decimal = Decimal(0),
    details: bool = True,
) -> _Live:
    consensus = read.consensus_of(session, month)
    broker = broker_book(session)
    book = read.stock_book(session, broker)
    ids = read.listed_ids(consensus) | {h.instrument_id for h in book.stocks}
    context = read.context_of(session, ids, month.month, now, details=details)
    priced = read.priced(book.stocks, context.closes)
    advice = method.advise(consensus, priced, context.closes, cash)
    return _Live(month, consensus, broker, book, context, advice)


def unsaved(session: Session, broker: BrokerBook | None) -> bool:
    """The latest Groww sync listed more holdings than it saved, such as an ISIN the app does
    not know, so the book it left is short of a stock. A status row from another sync than the
    book cannot vouch for it, so it counts as short too.
    """
    if broker is None:
        return False
    status = session.execute(
        select(ProviderStatus.synced_at, ProviderStatus.holdings).where(
            ProviderStatus.provider == Provider.GROWW
        )
    ).first()
    if status is None or status.synced_at != broker.synced_at:
        return True
    return status.holdings is not None and status.holdings > len(broker.snapshots)


def groww_waiting(session: Session, broker: BrokerBook | None, today: date) -> PlanWaiting | None:
    """Why Groww's latest sync is not his whole book today, by the same test a plan needs."""
    previous = load_calendar(session).previous_trading_day(today)
    return plan.groww_waiting(
        None if broker is None else broker.as_of, previous, unsaved=unsaved(session, broker)
    )


def basis_day(calendar: Calendar, priced_on: date, holdings_as_of: date) -> date:
    """The last day a stock's price and Groww's count are surely on one basis. Groww credits
    split and bonus shares a day or two after the ex-date, so a count is trusted only up to two
    sessions before its sync, and a price only up to its close.
    """
    settled = calendar.previous_trading_day(calendar.previous_trading_day(holdings_as_of))
    return min(priced_on, settled)


def _splitting(session: Session, live: _Live, calendar: Calendar, today: date) -> tuple[str, ...]:
    """The picks and holdings with a split or bonus ex after their basis day and on or before
    today: their close and Groww's count may be from either side of it.
    """
    if live.book.as_of is None:
        return ()
    names = {h.instrument_id: h.name for h in live.book.stocks}
    for pick in live.consensus.picks:
        stock = pick.ranked.stock
        if stock.instrument_id is not None:
            names.setdefault(stock.instrument_id, stock.name)
    basis = {
        i: basis_day(calendar, close.day, live.book.as_of)
        for i, close in live.context.closes.items()
        if i in names
    }
    if not basis:
        return ()
    found = split_days(session, basis, min(basis.values()), today)
    return tuple(
        sorted(names[i] for i, days in found.items() if any(day > basis[i] for day in days))
    )


def _waiting(
    session: Session, live: _Live, now: datetime
) -> tuple[PlanWaiting | None, tuple[str, ...]]:
    """Why no plan can be built from `live`, and the stocks a split wait is about."""
    today = now.astimezone(IST).date()
    calendar = load_calendar(session)
    previous = calendar.previous_trading_day(today)
    splitting = _splitting(session, live, calendar, today)
    waiting = plan.waiting(
        live.advice,
        live.book.as_of,
        previous,
        unsaved=unsaved(session, live.broker),
        splitting=bool(splitting),
    )
    return waiting, splitting if waiting is PlanWaiting.SPLIT_PENDING else ()


def _newest(session: Session) -> PicksPlan | None:
    return session.scalars(
        select(PicksPlan).order_by(PicksPlan.built_at.desc(), PicksPlan.id.desc()).limit(1)
    ).first()


def _current(session: Session, month: Month) -> PicksPlan | None:
    newest = _newest(session)
    return newest if newest is not None and newest.month == month.month else None


def _lines(session: Session, plan_id: int) -> tuple[Line, ...]:
    rows = session.scalars(
        select(PicksPlanLine)
        .where(PicksPlanLine.plan_id == plan_id)
        .order_by(PicksPlanLine.position)
    )
    return tuple(Line(**{name: getattr(row, name) for name in LINE_FIELDS}) for row in rows)


def split_days(
    session: Session,
    ids: Collection[int],
    after: date,
    through: date,
    types: Collection[CorporateActionType] = SHARE_COUNT_ACTIONS,
) -> dict[int, list[date]]:
    """Every ex-date of a split or bonus, or another of `types`, after `after` and on or before
    `through`, by instrument, earliest first. One announced for a later day has not changed any
    count yet. Upstox's feed lists splits and bonuses, never a demerger.
    """
    listed = [ListedAction(t.value) for t in types if t is not CorporateActionType.DEMERGER]
    found: dict[int, set[date]] = {}
    queries = (
        select(CorporateAction.instrument_id, CorporateAction.ex_date).where(
            CorporateAction.instrument_id.in_(ids),
            CorporateAction.type.in_(types),
            CorporateAction.ex_date > after,
            CorporateAction.ex_date <= through,
        ),
        select(ListedActionSnapshot.instrument_id, ListedActionSnapshot.ex_date).where(
            ListedActionSnapshot.instrument_id.in_(ids),
            ListedActionSnapshot.kind.in_(listed),
            ListedActionSnapshot.ex_date > after,
            ListedActionSnapshot.ex_date <= through,
        ),
    )
    for query in queries:
        for instrument_id, ex_date in session.execute(query):
            found.setdefault(instrument_id, set()).add(ex_date)
    return {instrument_id: sorted(days) for instrument_id, days in found.items()}


def _plan_splits(
    session: Session, row: PicksPlan, stored: Sequence[Line], now: datetime
) -> dict[str, date]:
    """By ISIN, the first split or bonus after each step's basis day, up to today."""
    calendar = load_calendar(session)
    priced = {
        line.instrument_id: (
            line.isin,
            basis_day(calendar, line.price_day or row.holdings_as_of, row.holdings_as_of),
        )
        for line in stored
        if line.instrument_id is not None
    }
    if not priced:
        return {}
    earliest = min(day for _, day in priced.values())
    found = {}
    for instrument_id, days in split_days(
        session, priced, earliest, now.astimezone(IST).date()
    ).items():
        isin, priced_on = priced[instrument_id]
        later = [day for day in days if day > priced_on]
        if later:
            found[isin] = later[0]
    return found


def _groww(
    stored: Sequence[Line],
    broker: BrokerBook | None,
    built_at: datetime,
    splits: Mapping[str, date],
) -> dict[str, Groww]:
    """Each line's quantity in the latest Groww sync after the plan was built. A stock Groww no
    longer lists holds none.
    """
    synced = broker is not None and broker.synced_at > built_at
    shown = {}
    for line in stored:
        quantity = None
        if broker is not None and synced and line.instrument_id is not None:
            snapshot = broker.snapshots.get(line.instrument_id)
            quantity = Decimal(0) if snapshot is None else snapshot.quantity
        shown[line.isin] = plan.groww(line, quantity, line.isin in splits)
    return shown


def _touched(stored: Sequence[Line], shown: Mapping[str, Groww]) -> bool:
    return any(line.placed_at is not None or shown[line.isin].done for line in stored)


def _replaceable(
    session: Session, newest: PicksPlan, month: Month, broker: BrokerBook | None, now: datetime
) -> bool:
    if newest.month != month.month:
        return True
    if newest.cash_stated:
        return False
    if newest.file_sha256 == month.file_sha256 and newest.rule == plan.RULE:
        return False
    stored = _lines(session, newest.id)
    splits = _plan_splits(session, newest, stored, now)
    return not _touched(stored, _groww(stored, broker, newest.built_at, splits))


def _write(session: Session, live: _Live, now: datetime, *, cash_stated: bool) -> Built:
    if live.broker is None:
        raise ValueError("a plan needs Groww's holdings")
    drafted = plan.lines(live.advice)
    sales = [
        PlannedSale(line.instrument_id, line.shares, line.price)
        for line in drafted
        if line.action in plan.SALES
        and line.instrument_id is not None
        and line.shares is not None
        and line.price is not None
    ]
    taxed = plan_tax(session, live.broker.account, sales, now.astimezone(IST).date())
    stored = []
    for line in drafted:
        found = None if line.instrument_id is None else taxed.sales.get(line.instrument_id)
        if found is not None and line.action in plan.SALES:
            line = replace(
                line,
                short_gain=found.short_gain,
                long_gain=found.long_gain,
                tax_refused=found.refused,
                tax_refused_kind=found.refused_kind,
                long_term_on=found.long_term_on,
                long_term_shares=found.long_term_shares,
                wait_saves=found.wait_saves,
            )
        stored.append(line)
    if read.current_month_hash(session) != (live.month.month, live.month.file_sha256):
        # A fund file stored while this build read the month would leave its ranks beside the
        # other file's hash, or build a plan for a month no longer current. The job runs again
        # soon.
        return Built(None, 0, None)
    budget = live.advice.budget
    # Rounded to the column first, so the stored budget is exactly the stored sum.
    stock_value = plan.money(budget.stock_value)
    kept_value = plan.money(budget.kept_value)
    cash = plan.money(budget.cash)
    row = PicksPlan(
        month=live.month.month,
        file_sha256=live.month.file_sha256,
        previous_month=live.month.previous_month,
        schemes_read=live.month.schemes_read,
        schemes_expected=live.month.schemes_expected,
        schemes_compared=live.month.schemes_compared,
        rule=plan.RULE,
        built_at=now,
        holdings_as_of=live.broker.as_of,
        stock_value=stock_value,
        kept_value=kept_value,
        cash=cash,
        cash_stated=cash_stated,
        budget=stock_value - kept_value + cash,
        tax_total=taxed.tax,
        tax_unestimated=taxed.unestimated,
        tax_refused=taxed.refused,
        exemption_used=taxed.exemption_used,
        trades_through=taxed.trades_through,
        tax_note=taxed.note,
    )
    session.add(row)
    session.flush()
    session.add_all(PicksPlanLine(plan_id=row.id, **asdict(line)) for line in stored)
    session.flush()
    return Built(row.id, 1 + len(stored), None)


def _late_tick(session: Session, broker: BrokerBook | None) -> LateTick | None:
    """The newest tick on any plan's step later than Groww's latest sync."""
    if broker is None:
        return None
    ticked = session.execute(
        select(PicksPlanLine.name, PicksPlanLine.placed_at)
        .where(PicksPlanLine.placed_at > broker.synced_at)
        .order_by(PicksPlanLine.placed_at.desc(), PicksPlanLine.plan_id.desc())
        .limit(1)
    ).first()
    return None if ticked is None else LateTick(ticked.name, ticked.placed_at, broker.synced_at)


def _build(
    session: Session, month: Month, now: datetime, *, replace_current: bool, cash: Decimal | None
) -> Built:
    if cash is not None:
        # Groww's shares from before a trade he placed, with the cash he copies after it, would
        # count that money twice.
        late = _late_tick(session, broker_book(session))
        if late is not None:
            return Built(None, 0, None, refused=RebuildRefusal.TICK_AFTER_SYNC, late_tick=late)
    live = _live(session, month, now, Decimal(0) if cash is None else cash)
    waiting, waiting_for = _waiting(session, live, now)
    if waiting is not None:
        return Built(None, 0, waiting, waiting_for)
    newest = _newest(session)
    if (
        not replace_current
        and newest is not None
        and not _replaceable(session, newest, month, live.broker, now)
    ):
        return Built(None, 0, None, current=newest.id)
    return _write(session, live, now, cash_stated=cash is not None)


def build(
    session: Session, now: datetime, *, rebuild: bool = False, cash: Decimal | None = None
) -> Built:
    """Build a plan from today's holdings when the data allows and the current plan may be
    replaced, in the caller's transaction. `rebuild` replaces the current plan whatever its
    state, under the same data conditions. `cash` is money he states is waiting in Groww, zero
    included, which the plan counts with his stocks; without it the plan counts his stocks only.
    With `cash`, refused when any plan's step was ticked after Groww's latest sync.
    """
    _lock(session)
    month = read.current_month(session)
    if month is None:
        return Built(None, 0, None, refused=RebuildRefusal.NO_FUND_LIST)
    return _build(session, month, now, replace_current=rebuild, cash=cash)


def rebuild(session: Session, now: datetime, cash: Decimal, shown_plan_id: int | None) -> Built:
    """Replace the current plan with one built from today's holdings and the cash he states, in
    the caller's transaction, under the job's data conditions. `shown_plan_id` is the plan he
    confirmed the rebuild over, None when he saw none. Refused when that is not the current plan,
    and when he ticked a step of any plan after Groww's latest sync.
    """
    _lock(session)
    month = read.current_month(session)
    if month is None:
        return Built(None, 0, None, refused=RebuildRefusal.NO_FUND_LIST)
    current = _current(session, month)
    if (None if current is None else current.id) != shown_plan_id:
        return Built(None, 0, None, refused=RebuildRefusal.PLAN_CHANGED)
    built = _build(session, month, now, replace_current=True, cash=cash)
    if built.plan_id is None and built.waiting is None and built.refused is None:
        # The month's file changed while the plan was worked out.
        return replace(built, refused=RebuildRefusal.PLAN_CHANGED)
    return built


def picks_plan(context: JobContext) -> int:
    return build(context.session, context.started_at).rows


@dataclass(frozen=True)
class Step:
    line: Line
    groww: Groww
    # The first ex-date of a split or bonus after the plan's Groww holdings, up to today.
    split_since: date | None
    cash_after: Decimal | None


@dataclass(frozen=True)
class PlanView:
    row: PicksPlan
    # The day the current month's file replaced the one the plan was built from.
    list_changed_on: date | None
    rule_changed: bool
    groww_synced_at: datetime | None
    costs: Costs
    done: int
    total: int
    # An earlier plan of the same month had a sale ticked or that Groww showed done when this
    # one was built, so this plan's tax leaves that sale out.
    earlier_sales_done: bool
    # The stocks with a split or bonus ex after a line's basis day and on or before the build
    # day: the plan was sized on prices and share counts from either side of it.
    late_split: tuple[str, ...]


@dataclass(frozen=True)
class PlannedToday:
    # The month as the plan was built from it, or the current month with no plan.
    month: Month
    # The fund file's industry by ISIN.
    industries: Mapping[str, str]
    advice: Advice
    holdings_as_of: date | None
    # Groww's latest sync. None before the first.
    groww_synced_at: datetime | None
    left_alone: tuple[str, ...]
    context: read.Context
    plan: PlanView | None
    # By ISIN. Empty with no plan.
    steps: Mapping[str, Step]
    # Why there is no plan, when there is none, and the stocks a split wait is about.
    waiting: PlanWaiting | None
    waiting_for: tuple[str, ...]
    # The day of his first plan.
    started_on: date | None


def _started_on(session: Session) -> date | None:
    first = session.scalar(select(func.min(PicksPlan.built_at)))
    return None if first is None else first.astimezone(IST).date()


def _earlier_sales_done(session: Session, row: PicksPlan, stored: Sequence[Line]) -> bool:
    """A sale of any earlier plan of the same month ticked, or that the Groww holdings this plan
    was built from show done. A stock this plan has no line for was not in those holdings.
    """
    earlier = session.scalars(
        select(PicksPlan.id).where(
            PicksPlan.month == row.month,
            tuple_(PicksPlan.built_at, PicksPlan.id) < tuple_(row.built_at, row.id),
        )
    ).all()
    held = {line.isin: line.held_quantity for line in stored}
    for plan_id in earlier:
        for line in _lines(session, plan_id):
            if not line.sized or line.action not in plan.SALES:
                continue
            quantity = held.get(line.isin) or Decimal(0)
            expected = line.expected_quantity
            if line.placed_at is not None or (expected is not None and quantity <= expected):
                return True
    return False


def _planned(
    session: Session, month: Month, row: PicksPlan, now: datetime, details: bool = True
) -> PlannedToday:
    broker = broker_book(session)
    stored = _lines(session, row.id)
    ids = {line.instrument_id for line in stored if line.instrument_id is not None}
    context = read.context_of(session, ids, month.month, now, details=details)
    splits = _plan_splits(session, row, stored, now)
    shown = _groww(stored, broker, row.built_at, splits)
    after = plan.cash_after(stored, row.cash)
    built_on = row.built_at.astimezone(IST).date()
    names = {line.isin: line.name for line in stored}
    steps = {
        line.isin: Step(line, shown[line.isin], splits.get(line.isin), after.get(line.isin))
        for line in stored
    }
    view = PlanView(
        row=row,
        list_changed_on=None
        if row.file_sha256 == month.file_sha256
        else month.imported_at.astimezone(IST).date(),
        rule_changed=row.rule != plan.RULE,
        groww_synced_at=None if broker is None else broker.synced_at,
        costs=plan.costs(stored, row.cash),
        done=plan.done(stored, shown),
        total=sum(1 for line in stored if line.sized),
        earlier_sales_done=_earlier_sales_done(session, row, stored),
        late_split=tuple(sorted(names[isin] for isin, day in splits.items() if day <= built_on)),
    )
    built_from = replace(
        month,
        file_sha256=row.file_sha256,
        previous_month=row.previous_month,
        schemes_read=row.schemes_read,
        schemes_expected=row.schemes_expected,
        schemes_compared=row.schemes_compared,
    )
    return PlannedToday(
        month=built_from,
        industries={line.isin: line.industry for line in stored if line.industry is not None},
        advice=Advice(Budget(row.stock_value, row.kept_value, row.cash, ()), plan.actions(stored)),
        holdings_as_of=row.holdings_as_of,
        groww_synced_at=None if broker is None else broker.synced_at,
        left_alone=read.stock_book(session, broker).left_alone,
        context=context,
        plan=view,
        steps=steps,
        waiting=None,
        waiting_for=(),
        started_on=_started_on(session),
    )


def today(session: Session, now: datetime, *, details: bool = True) -> PlannedToday | None:
    """The current plan's actions as stored, or without one the live advice and why there is no
    plan. None when no usable month is stored. Without `details` the context carries only the
    closes, not the month's ranges, the news or the sectors.
    """
    month = read.current_month(session)
    if month is None:
        return None
    current = _current(session, month)
    if current is not None:
        return _planned(session, month, current, now, details)
    live = _live(session, month, now, details=details)
    waiting, waiting_for = _waiting(session, live, now)
    return PlannedToday(
        month=month,
        industries={r.stock.isin: r.stock.industry for r in live.consensus.ranked},
        advice=live.advice,
        holdings_as_of=live.book.as_of,
        groww_synced_at=None if live.broker is None else live.broker.synced_at,
        left_alone=live.book.left_alone,
        context=live.context,
        plan=None,
        steps={},
        waiting=waiting or PlanWaiting.NOT_BUILT,
        waiting_for=waiting_for,
        started_on=_started_on(session),
    )


def set_placed(session: Session, plan_id: int, isin: str, placed: bool, now: datetime) -> None:
    """Tick a step of the current plan as placed in Groww, or clear the tick, in the caller's
    transaction. A note for him: nothing is sent anywhere.
    """
    _lock(session)
    month = read.current_month(session)
    current = None if month is None else _current(session, month)
    if current is None or current.id != plan_id:
        raise PlanNotCurrentError(f"Plan {plan_id} is not the current plan.")
    row = session.scalars(
        select(PicksPlanLine)
        .where(PicksPlanLine.plan_id == plan_id, PicksPlanLine.isin == isin)
        .with_for_update()
    ).first()
    if row is None:
        raise PlanLineNotFoundError(f"Plan {plan_id} has no step for {isin}.")
    line = Line(**{name: getattr(row, name) for name in LINE_FIELDS})
    if not line.sized:
        what = "a buy of less than one share" if row.action is PlanAction.BUY else row.action.value
        raise PlanLineNotSizedError(f"The step for {isin} is {what}, which has nothing to place.")
    if not placed:
        row.placed_at = None
    elif row.placed_at is None:
        row.placed_at = now
    session.flush()
