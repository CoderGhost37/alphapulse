"""Check followed instruments for live price crossings and saved stops."""

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Engine, and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.live import Quote, Symbol
from alphapulse.market_calendar import Calendar
from alphapulse.maths.signals import CrossState, cross_step
from alphapulse.models import AlertEvent, AlertRule, Instrument
from alphapulse.models.enums import AlertTrigger, RuleCadence, WatchlistBook
from alphapulse.rules.conditions import PriceCross
from alphapulse.rules.evidence import Comparison, Evidence, Figure, Reading, Relation, Unit
from alphapulse.rules.store import condition_of, snapshot

log = logging.getLogger(__name__)
FRESH = timedelta(seconds=30)
RETRY = timedelta(seconds=5)
CROSS_RELATION = {"up": Relation.CROSSED_ABOVE, "down": Relation.CROSSED_BELOW}


@dataclass(frozen=True)
class Rule:
    id: int
    version: int
    effective_at: datetime
    stop: Decimal | None
    cross: PriceCross | None


@dataclass(frozen=True)
class Mark:
    at: datetime
    side: CrossState
    last_unequal_price: Decimal | None


@dataclass(frozen=True)
class Hit:
    rule: Rule
    isin: str
    day: date
    traded_at: datetime
    trigger: AlertTrigger
    evidence: Evidence


def _evidence(
    day: date,
    price: Decimal,
    level: Decimal,
    level_label: str,
    relation: Relation,
    formula: str,
    previous: Decimal | None = None,
) -> Evidence:
    left = Figure(label="Last trade", value=price, unit=Unit.RUPEES)
    right = Figure(label=level_label, value=level, unit=Unit.RUPEES)
    figures: Sequence[Figure] = (left, right)
    if previous is not None:
        figures = (
            Figure(label="Trade before crossing", value=previous, unit=Unit.RUPEES),
            *figures,
        )
    return Evidence(
        day=day,
        close=price,
        formula=formula,
        readings=tuple(
            Reading(label=figure.label, day=day, value=figure.value, unit=figure.unit)
            for figure in figures
        ),
        comparison=Comparison(left=left, relation=relation, right=right),
    )


def _in_cooldown(session: Session, rule: AlertRule, hit: Hit, calendar: Calendar) -> bool:
    if hit.trigger is AlertTrigger.STOP or rule.cooldown_sessions == 0:
        return False
    last = session.scalar(
        select(func.max(AlertEvent.session)).where(
            AlertEvent.rule_id == rule.id,
            AlertEvent.rule_version == rule.version,
            AlertEvent.instrument_id == rule.instrument_id,
            AlertEvent.trigger == hit.trigger,
            AlertEvent.session <= hit.day,
        )
    )
    if last is None:
        return False
    end = last
    for _ in range(rule.cooldown_sessions):
        if end >= hit.day:
            return True
        end = calendar.next_trading_day(end)
    return end >= hit.day


class LiveAlerts:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._rules: dict[Symbol, list[Rule]] = {}
        self._marks: dict[tuple[int, int], Mark] = {}
        self._day: date | None = None
        self._fired: set[tuple[int, AlertTrigger]] = set()
        self._pending: dict[tuple[date, int, AlertTrigger], Hit] = {}
        self._retry_at: datetime | None = None

    def disconnect(self) -> None:
        self._marks.clear()

    def refresh(self, session: Session, followed: Iterable[Symbol]) -> None:
        isins = [symbol.code for symbol in followed if symbol.kind == "isin"]
        rows = session.execute(
            select(AlertRule, Instrument.isin)
            .join(Instrument, Instrument.id == AlertRule.instrument_id)
            .where(
                AlertRule.enabled.is_(True),
                Instrument.isin.in_(isins),
                or_(
                    AlertRule.cadence == RuleCadence.TICK,
                    and_(AlertRule.book == WatchlistBook.SHORT_TERM, AlertRule.stop.is_not(None)),
                ),
            )
        )
        active: dict[Symbol, list[Rule]] = {}
        for rule, isin in rows:
            condition = condition_of(rule) if rule.cadence is RuleCadence.TICK else None
            cross = condition if isinstance(condition, PriceCross) else None
            stop = rule.stop if rule.book is WatchlistBook.SHORT_TERM else None
            active.setdefault(Symbol("isin", isin), []).append(
                Rule(rule.id, rule.version, rule.version_from, stop, cross)
            )
        self._rules = active
        live = {
            (r.id, r.version) for rules in active.values() for r in rules if r.cross is not None
        }
        self._marks = {key: mark for key, mark in self._marks.items() if key in live}

    def _cross(self, rule: Rule, price: Decimal, at: datetime, day: date) -> Evidence | None:
        if rule.cross is None:
            return None
        key = (rule.id, rule.version)
        previous = self._marks.get(key)
        if previous is not None and at <= previous.at:
            return None
        before = CrossState() if previous is None else previous.side
        side, crossed = cross_step(before, price, rule.cross.level)
        last = None if previous is None else previous.last_unequal_price
        self._marks[key] = Mark(at, side, last if price == rule.cross.level else price)
        if crossed != rule.cross.direction.value:
            return None
        return _evidence(
            day,
            price,
            rule.cross.level,
            "Price level",
            CROSS_RELATION[rule.cross.direction.value],
            "Two live trades on opposite sides of the price level",
            last,
        )

    def _queue(self, hit: Hit) -> None:
        key = (hit.day, hit.rule.id, hit.trigger)
        pending = self._pending.get(key)
        if pending is None or pending.rule.version < hit.rule.version:
            self._pending[key] = hit

    def take(self, quotes: Mapping[Symbol, Quote], calendar: Calendar, now: datetime) -> None:
        day = now.astimezone(IST).date()
        if self._day != day:
            self._day = day
            self._fired.clear()
            self.disconnect()
        for symbol in self._rules.keys() & quotes.keys():
            quote = quotes[symbol]
            at = quote.traded_at
            if at is None or not now - FRESH <= at <= now:
                continue
            market = calendar.session_at(at)
            if market is None or market.day != day:
                continue
            for rule in self._rules[symbol]:
                if at < rule.effective_at:
                    continue
                if (rule.id, AlertTrigger.TICK) not in self._fired and (
                    crossing := self._cross(rule, quote.price, at, day)
                ):
                    self._queue(Hit(rule, symbol.code, day, at, AlertTrigger.TICK, crossing))
                if (
                    rule.stop is not None
                    and quote.price <= rule.stop
                    and (rule.id, AlertTrigger.STOP) not in self._fired
                ):
                    stop = _evidence(
                        day,
                        quote.price,
                        rule.stop,
                        "Saved stop",
                        Relation.AT_OR_BELOW,
                        "Last trade at or below the saved stop",
                    )
                    self._queue(Hit(rule, symbol.code, day, at, AlertTrigger.STOP, stop))

    def flush(self, calendar: Calendar, now: datetime, *, force: bool = False) -> None:
        if not self._pending or (not force and self._retry_at is not None and now < self._retry_at):
            return
        fired = set()
        try:
            with Session(self._engine) as session, session.begin():
                ids = {hit.rule.id for hit in self._pending.values()}
                rules = {
                    rule.id: rule
                    for rule in session.scalars(
                        select(AlertRule)
                        .where(AlertRule.id.in_(ids))
                        .order_by(AlertRule.id)
                        .with_for_update()
                    )
                }
                for hit in self._pending.values():
                    rule = rules.get(hit.rule.id)
                    if rule is None or not rule.enabled or rule.version != hit.rule.version:
                        continue
                    if not _in_cooldown(session, rule, hit, calendar):
                        session.execute(
                            insert(AlertEvent)
                            .values(
                                rule_id=rule.id,
                                rule_version=rule.version,
                                instrument_id=rule.instrument_id,
                                session=hit.day,
                                trigger=hit.trigger,
                                recorded_at=now,
                                traded_at=hit.traded_at,
                                rule=snapshot(rule, hit.isin),
                                evidence=hit.evidence.model_dump(mode="json"),
                            )
                            .on_conflict_do_nothing(constraint="uq_alert_event_dedupe")
                        )
                    if hit.day == self._day:
                        fired.add((rule.id, hit.trigger))
        except SQLAlchemyError:
            log.warning("could not store live rule alerts; will retry", exc_info=True)
            self._retry_at = now + RETRY
            return
        self._retry_at = None
        self._fired.update(fired)
        self._pending.clear()
