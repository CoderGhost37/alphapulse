"""The stored monthly fund picks plan: the `picks_plan` job that builds it, the read behind
`GET /api/picks/today`, and the tick that marks a step placed.

Which plan is current. The newest plan by `built_at`, while its month is the current fund month.
A plan for an older month is never shown: the job builds the new month's plan as soon as the
data allows. When only the month file's hash or `plan.RULE` changed, the plan is replaced only
while untouched, with no step ticked and none that Groww shows done. A touched plan stays, read
from its own lines, and the read says the list changed after it was built. A new plan never
carries ticks over. The build and the tick take one advisory lock, so a tick never lands on a
plan that a build is replacing.

The tax of the sales is worked once, as the plan is built, and never again: after his first
sale Groww's quantity and the lots disagree until he uploads the trades, so a later estimate
would refuse or come out low.
"""

import hashlib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import BrokerBook, broker_book
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import CorporateAction, ListedActionSnapshot, PicksPlan, PicksPlanLine
from alphapulse.models.enums import CorporateActionType, ListedAction, PlanAction
from alphapulse.picks import method, plan, read
from alphapulse.picks.method import Advice, Budget, Consensus, Month
from alphapulse.picks.plan import Costs, Groww, Line, PlanWaiting
from alphapulse.tax.plan import PlannedSale, plan_tax

LINE_FIELDS = tuple(Line.__dataclass_fields__)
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


@dataclass(frozen=True)
class Built:
    """What a build did: the new plan's id and rows written, or why it built none."""

    plan_id: int | None
    rows: int
    waiting: PlanWaiting | None
    # Set when a current plan stands and nothing needed replacing.
    current: int | None = None


@dataclass(frozen=True)
class _Live:
    month: Month
    consensus: Consensus
    broker: BrokerBook | None
    book: read.StockBook
    context: read.Context
    advice: Advice


def _live(session: Session, month: Month, now: datetime) -> _Live:
    consensus = read.consensus_of(session, month)
    broker = broker_book(session)
    book = read.stock_book(session, broker)
    ids = read.listed_ids(consensus) | {h.instrument_id for h in book.stocks}
    context = read.context_of(session, ids, month.month, now)
    advice = method.advise(consensus, read.priced(book.stocks, context.closes), context.closes)
    return _Live(month, consensus, broker, book, context, advice)


def _waiting(session: Session, live: _Live, now: datetime) -> PlanWaiting | None:
    today = now.astimezone(IST).date()
    previous = load_calendar(session).previous_trading_day(today)
    return plan.waiting(live.advice, live.book.as_of, previous)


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


def _splits(session: Session, ids: Collection[int], after: date, through: date) -> dict[int, date]:
    """The first ex-date of a split or bonus after `after` and on or before `through`, by
    instrument. One announced for a later day has not changed any count yet.
    """
    found: dict[int, date] = {}
    queries = (
        select(CorporateAction.instrument_id, func.min(CorporateAction.ex_date))
        .where(
            CorporateAction.instrument_id.in_(ids),
            CorporateAction.type.in_([CorporateActionType.SPLIT, CorporateActionType.BONUS]),
            CorporateAction.ex_date > after,
            CorporateAction.ex_date <= through,
        )
        .group_by(CorporateAction.instrument_id),
        select(ListedActionSnapshot.instrument_id, func.min(ListedActionSnapshot.ex_date))
        .where(
            ListedActionSnapshot.instrument_id.in_(ids),
            ListedActionSnapshot.kind.in_([ListedAction.SPLIT, ListedAction.BONUS]),
            ListedActionSnapshot.ex_date > after,
            ListedActionSnapshot.ex_date <= through,
        )
        .group_by(ListedActionSnapshot.instrument_id),
    )
    for query in queries:
        for instrument_id, ex_date in session.execute(query):
            found[instrument_id] = min(ex_date, found.get(instrument_id, ex_date))
    return found


def _plan_splits(
    session: Session, row: PicksPlan, stored: Sequence[Line], now: datetime
) -> dict[str, date]:
    """By ISIN, the first split or bonus since the plan's Groww holdings, up to today."""
    ids = {line.instrument_id: line.isin for line in stored if line.instrument_id is not None}
    found = _splits(session, ids, row.holdings_as_of, now.astimezone(IST).date())
    return {ids[instrument_id]: ex_date for instrument_id, ex_date in found.items()}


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
    if newest.file_sha256 == month.file_sha256 and newest.rule == plan.RULE:
        return False
    stored = _lines(session, newest.id)
    splits = _plan_splits(session, newest, stored, now)
    return not _touched(stored, _groww(stored, broker, newest.built_at, splits))


def _write(session: Session, live: _Live, now: datetime) -> Built:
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
                long_term_on=found.long_term_on,
                long_term_shares=found.long_term_shares,
                wait_saves=found.wait_saves,
            )
        stored.append(line)
    budget = live.advice.budget
    # Rounded to the column first, so the stored budget is exactly the stored difference.
    stock_value = plan.money(budget.stock_value)
    kept_value = plan.money(budget.kept_value)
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
        budget=stock_value - kept_value,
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


def build(session: Session, now: datetime, *, rebuild: bool = False) -> Built:
    """Build a plan from today's holdings when the data allows and the current plan may be
    replaced, in the caller's transaction. `rebuild` replaces the current plan whatever its
    state, under the same data conditions.
    """
    _lock(session)
    month = read.current_month(session)
    if month is None:
        return Built(None, 0, None)
    live = _live(session, month, now)
    waiting = _waiting(session, live, now)
    if waiting is not None:
        return Built(None, 0, waiting)
    newest = _newest(session)
    if (
        not rebuild
        and newest is not None
        and not _replaceable(session, newest, month, live.broker, now)
    ):
        return Built(None, 0, None, current=newest.id)
    return _write(session, live, now)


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


@dataclass(frozen=True)
class PlannedToday:
    # The month as the plan was built from it, or the current month with no plan.
    month: Month
    # The fund file's industry by ISIN.
    industries: Mapping[str, str]
    advice: Advice
    holdings_as_of: date | None
    left_alone: tuple[str, ...]
    context: read.Context
    plan: PlanView | None
    # By ISIN. Empty with no plan.
    steps: Mapping[str, Step]
    # Why there is no plan, when there is none.
    waiting: PlanWaiting | None
    # The day of his first plan.
    started_on: date | None


def _started_on(session: Session) -> date | None:
    first = session.scalar(select(func.min(PicksPlan.built_at)))
    return None if first is None else first.astimezone(IST).date()


def _planned(session: Session, month: Month, row: PicksPlan, now: datetime) -> PlannedToday:
    broker = broker_book(session)
    stored = _lines(session, row.id)
    ids = {line.instrument_id for line in stored if line.instrument_id is not None}
    context = read.context_of(session, ids, month.month, now)
    splits = _plan_splits(session, row, stored, now)
    shown = _groww(stored, broker, row.built_at, splits)
    after = plan.cash_after(stored)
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
        costs=plan.costs(stored),
        done=plan.done(stored, shown),
        total=sum(1 for line in stored if line.sized),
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
        advice=Advice(Budget(row.stock_value, row.kept_value, ()), plan.actions(stored)),
        holdings_as_of=row.holdings_as_of,
        left_alone=read.stock_book(session, broker).left_alone,
        context=context,
        plan=view,
        steps=steps,
        waiting=None,
        started_on=_started_on(session),
    )


def today(session: Session, now: datetime) -> PlannedToday | None:
    """The current plan's actions as stored, or without one the live advice and why there is no
    plan. None when no usable month is stored.
    """
    month = read.current_month(session)
    if month is None:
        return None
    current = _current(session, month)
    if current is not None:
        return _planned(session, month, current, now)
    live = _live(session, month, now)
    return PlannedToday(
        month=month,
        industries={r.stock.isin: r.stock.industry for r in live.consensus.ranked},
        advice=live.advice,
        holdings_as_of=live.book.as_of,
        left_alone=live.book.left_alone,
        context=live.context,
        plan=None,
        steps={},
        waiting=_waiting(session, live, now) or PlanWaiting.NOT_BUILT,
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
