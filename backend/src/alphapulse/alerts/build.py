"""Alerts written once each as a suggestion in the Alerts inbox, from which every channel sends
them. The key (`detail.key`) is one per type, IST day and stock, so building again adds nothing.

- From today's stored Today day, once it is built: a holding Today sells because its trend
  turned down at the close, a holding that came near the sell rank or the pool's edge, and a
  top buy that waits for a slot. They read the stored calls and never change one. One that
  goes on from day to day is told once, not every day.
- From the feed's latest quotes during the session: a holding far from the previous close, or
  at a circuit limit.
  The feed's one socket already follows his holdings, so this asks no broker for anything. A
  holding the feed does not follow has no quote and raises none.
"""

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.alerts import derive
from alphapulse.alerts.detail import ALERT, Alert, BigMove, DayAlert, day_key, events, key
from alphapulse.alerts.words import action, headline
from alphapulse.clock import IST
from alphapulse.daily import store as days
from alphapulse.holdings.broker import broker_book
from alphapulse.jobs.job import JobContext
from alphapulse.live import CircuitSide, LiveReader, Quote, Symbol
from alphapulse.models import Instrument, Suggestion
from alphapulse.models.enums import SuggestionKind, SuggestionState
from alphapulse.picks.plan_store import split_days
from alphapulse.settings import Settings
from alphapulse.suggestions.channels import deliver, deliver_grok, notify


def _exists(session: Session, found: str) -> bool:
    return session.scalar(select(Suggestion.id).where(Suggestion.key == found)) is not None


def _write(session: Session, alerts: Iterable[Alert], now: datetime) -> int:
    added = 0
    for alert in alerts:
        found = key(alert)
        if _exists(session, found):
            continue
        suggestion = Suggestion(
            kind=SuggestionKind.ALERT,
            key=found,
            headline=headline(alert),
            action=action(alert),
            detail=ALERT.dump_python(alert, mode="json"),
            created_at=now,
            state=SuggestionState.OPEN,
            state_changed_at=now,
        )
        session.add(suggestion)
        session.flush()
        notify(session, suggestion, now)
        added += 1
    return added


def _read(stored: days.Stored) -> derive.Stored:
    return derive.Stored(stored.day, stored.body.pool, stored.body.traded)


def _told(session: Session, alert: DayAlert) -> bool:
    """Whether an alert already written told him this. Goes back through the stored days on
    which it held without a break to the one whose alert was written. A day whose alert was
    never written, such as one from before alerts or while the worker was down, tells nothing.
    """
    day = alert.trade_date
    while (before := days.previous(session, day)) is not None:
        day = before.day.trade_date
        same = [
            a
            for a in derive.from_day(_read(before))
            if (a.alert, a.isin) == (alert.alert, alert.isin) and events(alert) <= events(a)
        ]
        if not same:
            return False
        if _exists(session, day_key(alert, day)):
            return True
    return False


def from_day(session: Session, now: datetime) -> int:
    """The new alerts of today's stored day, in the caller's transaction. None before it is
    built.
    """
    stored = days.stored_on(session, now.astimezone(IST).date())
    if stored is None:
        return 0
    found = [a for a in derive.from_day(_read(stored)) if not _exists(session, key(a))]
    return _write(session, [a for a in found if not _told(session, a)], now)


def _hit_circuit(session: Session, move: BigMove) -> bool:
    """Whether he was already told the stock hit the circuit limit on this side that day."""
    side: CircuitSide = "upper" if move.change_pct > 0 else "lower"
    return _exists(session, key(move.model_copy(update={"circuit": side})))


def from_quotes(session: Session, now: datetime, quotes: Mapping[Symbol, Quote]) -> int:
    """The big moves among his holdings at Groww's latest sync, in the caller's transaction.
    A stock that comes off a circuit limit it was already alerted for is no news, unless it has
    since made a big move the other way.
    """
    broker = broker_book(session)
    if broker is None:
        return 0
    ids = [i for i, s in broker.snapshots.items() if s.quantity > 0]
    rows = session.scalars(select(Instrument).where(Instrument.id.in_(ids))).all()
    today = now.astimezone(IST).date()
    # A split can give the stock a new ISIN while its action stays on the old one, so every
    # instrument of a held symbol is read.
    symbols = {r.symbol for r in rows if r.symbol is not None}
    named = session.execute(
        select(Instrument.id, Instrument.symbol).where(Instrument.symbol.in_(symbols))
    )
    known = {i: symbol for i, symbol in named}
    actions = split_days(
        session, {*ids, *known}, today - timedelta(days=1), today, days.COUNT_ACTIONS
    )
    split = {known[i] for i in actions if i in known}
    held = [derive.Holding(r.isin, r.symbol or r.name, r.name) for r in rows]
    by_isin = {s.code: q for s, q in quotes.items() if s.kind == "isin"}
    moved = frozenset(r.isin for r in rows if r.id in actions or r.symbol in split)
    moves = derive.big_moves(held, by_isin, today, moved)
    return _write(
        session, [m for m in moves if m.circuit is not None or not _hit_circuit(session, m)], now
    )


def live_alerts(context: JobContext) -> int:
    """Writes the big moves the feed's quotes show, then sends what is due on every channel."""
    settings = Settings()
    redis = Redis.from_url(settings.redis_url, socket_timeout=2, socket_connect_timeout=2)
    try:
        quotes = LiveReader(redis).quotes()
    finally:
        redis.close()
    # Committed before anything is sent, on a session of its own, as the suggestions job does.
    with Session(context.engine) as session:
        added = from_quotes(session, context.started_at, quotes)
        session.commit()
        return (
            added
            + deliver(session, settings, context.started_at)
            + deliver_grok(session, settings, context.started_at)
        )
