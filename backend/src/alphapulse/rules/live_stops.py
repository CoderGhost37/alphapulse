"""Turn a fresh in-session trade at or below a saved stop into an alert event."""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.live import Quote, Symbol
from alphapulse.market_calendar import Calendar
from alphapulse.models import AlertEvent, AlertRule, Instrument
from alphapulse.models.enums import AlertTrigger, WatchlistBook
from alphapulse.rules.evidence import Comparison, Evidence, Figure, Reading, Relation, Unit
from alphapulse.rules.store import snapshot

log = logging.getLogger(__name__)
FRESH = timedelta(seconds=30)
RETRY = timedelta(seconds=5)


@dataclass(frozen=True)
class Stop:
    rule_id: int
    version: int
    effective_at: datetime
    amount: Decimal


@dataclass(frozen=True)
class Hit:
    stop: Stop
    isin: str
    day: date
    traded_at: datetime
    price: Decimal

    def evidence(self) -> Evidence:
        left = Figure(label="Last trade", value=self.price, unit=Unit.RUPEES)
        right = Figure(label="Saved stop", value=self.stop.amount, unit=Unit.RUPEES)
        return Evidence(
            day=self.day,
            close=self.price,
            formula="Last trade at or below the saved stop",
            readings=(
                Reading(label=left.label, day=self.day, value=left.value, unit=left.unit),
                Reading(label=right.label, day=self.day, value=right.value, unit=right.unit),
            ),
            comparison=Comparison(left=left, relation=Relation.AT_OR_BELOW, right=right),
        )


class LiveStops:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._stops: dict[Symbol, list[Stop]] = {}
        self._day: date | None = None
        self._fired: set[int] = set()
        self._pending: dict[tuple[date, int], Hit] = {}
        self._retry_at: datetime | None = None

    def refresh(self, session: Session, followed: Iterable[Symbol]) -> None:
        isins = [symbol.code for symbol in followed if symbol.kind == "isin"]
        rows = session.execute(
            select(AlertRule, Instrument.isin)
            .join(Instrument, Instrument.id == AlertRule.instrument_id)
            .where(
                AlertRule.enabled.is_(True),
                AlertRule.book == WatchlistBook.SHORT_TERM,
                AlertRule.stop.is_not(None),
                Instrument.isin.in_(isins),
            )
        )
        stops: dict[Symbol, list[Stop]] = {}
        for rule, isin in rows:
            if rule.stop is not None:
                stops.setdefault(Symbol("isin", isin), []).append(
                    Stop(rule.id, rule.version, rule.version_from, rule.stop)
                )
        self._stops = stops

    def take(self, quotes: Mapping[Symbol, Quote], calendar: Calendar, now: datetime) -> None:
        day = now.astimezone(IST).date()
        if self._day != day:
            self._day = day
            self._fired.clear()
        for symbol in self._stops.keys() & quotes.keys():
            quote = quotes[symbol]
            at = quote.traded_at
            if at is None or not now - FRESH <= at <= now:
                continue
            market = calendar.session_at(at)
            if market is None or market.day != day:
                continue
            for stop in self._stops[symbol]:
                if (
                    at >= stop.effective_at
                    and quote.price <= stop.amount
                    and stop.rule_id not in self._fired
                ):
                    key = (day, stop.rule_id)
                    self._pending.setdefault(key, Hit(stop, symbol.code, day, at, quote.price))

    def flush(self, now: datetime, *, force: bool = False) -> None:
        if not self._pending or (not force and self._retry_at is not None and now < self._retry_at):
            return
        fired = set()
        try:
            with Session(self._engine) as session, session.begin():
                rules = {
                    rule.id: rule
                    for rule in session.scalars(
                        select(AlertRule)
                        .where(
                            AlertRule.id.in_([hit.stop.rule_id for hit in self._pending.values()])
                        )
                        .order_by(AlertRule.id)
                        .with_for_update()
                    )
                }
                for hit in self._pending.values():
                    rule = rules.get(hit.stop.rule_id)
                    if rule is None or not rule.enabled or rule.version != hit.stop.version:
                        continue
                    session.execute(
                        insert(AlertEvent)
                        .values(
                            rule_id=rule.id,
                            rule_version=rule.version,
                            instrument_id=rule.instrument_id,
                            session=hit.day,
                            trigger=AlertTrigger.STOP,
                            recorded_at=now,
                            traded_at=hit.traded_at,
                            rule=snapshot(rule, hit.isin),
                            evidence=hit.evidence().model_dump(mode="json"),
                        )
                        .on_conflict_do_nothing(constraint="uq_alert_event_dedupe")
                    )
                    if hit.day == self._day:
                        fired.add(rule.id)
        except SQLAlchemyError:
            log.warning("could not store live stop alerts; will retry", exc_info=True)
            self._retry_at = now + RETRY
            return
        self._retry_at = None
        self._fired.update(fired)
        self._pending.clear()
