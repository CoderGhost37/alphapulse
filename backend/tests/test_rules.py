"""Rules stored and audited, and the `rules` job over stored bars, on a fixed clock."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.models import (
    Account,
    AlertEvent,
    AlertRuleState,
    AuditLog,
    Candidate,
    Instrument,
    Lot,
    PriceBar,
    Transaction,
    WatchlistEntry,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CandidateState,
    RulePhase,
    RuleScope,
    Source,
    Timeframe,
    TransactionType,
    WatchlistBook,
    WatchlistOrigin,
)
from alphapulse.rules import store
from alphapulse.rules.conditions import Direction, Drawdown, PriceCross
from alphapulse.rules.evaluate import evaluate
from alphapulse.rules.store import Draft, InvalidRuleError, RuleNotFoundError

D = Decimal
FIRST = date(2026, 1, 5)
# Between two closes, so no close touches it.
LEVEL = D("115.5")


def evening(day: date) -> datetime:
    return datetime.combine(day, time(17, 30), IST)


def trading_days(count: int) -> list[date]:
    days: list[date] = []
    day = FIRST
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


DAYS = trading_days(240)


def wave(i: int) -> Decimal:
    """Rises from 100 to 130 over 30 sessions and falls back over the next 30."""
    phase = i % 60
    return D(100) + D(phase if phase < 30 else 60 - phase)


def add_instrument(session: Session, isin: str, symbol: str, sessions: int = 240) -> Instrument:
    instrument = Instrument(isin=isin, symbol=symbol, name=symbol, asset_class=AssetClass.EQUITY)
    session.add(instrument)
    session.flush()
    for i, day in enumerate(DAYS[:sessions]):
        close = wave(i)
        session.add(
            PriceBar(
                instrument_id=instrument.id,
                timeframe=Timeframe.DAY,
                starts_at=datetime.combine(day, time(0), IST),
                open=close,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=1000,
            )
        )
    session.flush()
    return instrument


def up_crossings(start: date, through: date) -> list[date]:
    """Sessions where the close ends above the level after ending below it, from `start`."""
    found = []
    for i in range(1, len(DAYS)):
        day = DAYS[i]
        if start <= day <= through and wave(i - 1) < LEVEL < wave(i):
            found.append(day)
    return found


def cross_rule(
    instrument: Instrument | None, scope: RuleScope = RuleScope.INSTRUMENT, **changes: Any
) -> Draft:
    values: dict[str, Any] = {
        "name": "Close above 115.5",
        "condition": PriceCross(direction=Direction.UP, level=LEVEL),
        "scope": scope,
        "instrument_id": None if instrument is None else instrument.id,
        "book": WatchlistBook.LONG_TERM,
        "cooldown_sessions": 0,
        "stop": None,
        "enabled": True,
    }
    return Draft(**{**values, **changes})


def events(session: Session) -> list[tuple[str, date, int]]:
    rows = session.execute(
        select(Instrument.symbol, AlertEvent.session, AlertEvent.rule_version)
        .join(Instrument, Instrument.id == AlertEvent.instrument_id)
        .order_by(AlertEvent.session, Instrument.symbol)
    ).all()
    return [(symbol or "", day, version) for symbol, day, version in rows]


def state(session: Session, rule_id: int, instrument: Instrument) -> AlertRuleState:
    return session.get_one(AlertRuleState, (rule_id, instrument.id))


def test_a_rule_fires_once_per_crossing_from_the_day_it_was_saved(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    saved_on = DAYS[40]
    rule = store.create(session, cross_rule(abc), now=evening(saved_on) - timedelta(hours=8))

    changed = evaluate(session, evening(DAYS[-1]))

    expected = up_crossings(saved_on, DAYS[-1])
    assert len(expected) == 3
    assert events(session) == [("ABC", day, 1) for day in expected]
    assert changed == len(expected) + 1
    row = state(session, rule.id, abc)
    assert row.starts_on == saved_on
    assert row.evaluated_through == DAYS[-1]
    # The close crossed back below after the last fire, which re-armed it.
    assert row.phase is RulePhase.ARMED
    assert row.fired_on == expected[-1]
    assert row.latest is not None
    assert row.latest["comparison"]["relation"] == "below"

    event = session.scalars(select(AlertEvent).order_by(AlertEvent.session)).first()
    assert event is not None
    assert event.rule["name"] == "Close above 115.5"
    assert event.rule["parameters"] == {"direction": "up", "level": "115.5"}
    assert event.rule["isin"] == "INE000A01011"
    assert event.evidence["comparison"]["relation"] == "crossed above"
    assert D(event.evidence["comparison"]["left"]["value"]) == wave(DAYS.index(expected[0]))
    assert event.evidence["day"] == expected[0].isoformat()


def test_a_rerun_and_a_later_evening_add_only_new_sessions(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    store.create(session, cross_rule(abc), now=evening(DAYS[0]))

    middle = DAYS[100]
    evaluate(session, evening(middle))
    first = events(session)
    assert [day for _, day, _ in first] == up_crossings(DAYS[0], middle)
    assert evaluate(session, evening(middle)) == 0
    assert events(session) == first

    # A run after missed evenings evaluates every session it missed.
    evaluate(session, evening(DAYS[-1]))
    assert [day for _, day, _ in events(session)] == up_crossings(DAYS[0], DAYS[-1])


def test_a_restated_history_never_adds_events_in_the_past(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    store.create(session, cross_rule(abc), now=evening(DAYS[0]))
    evaluate(session, evening(DAYS[-1]))
    before = events(session)

    # Upstox restates old bars after a split: the whole series moves up by a fifth.
    for bar in session.scalars(select(PriceBar).where(PriceBar.instrument_id == abc.id)):
        bar.open, bar.close = bar.open * D("1.2"), bar.close * D("1.2")
        bar.high, bar.low = bar.high * D("1.2"), bar.low * D("1.2")
    session.flush()
    assert evaluate(session, evening(DAYS[-1])) >= 0
    assert events(session) == before


def test_a_cooldown_is_counted_in_stored_sessions(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    rule = store.create(session, cross_rule(abc, cooldown_sessions=60), now=evening(DAYS[0]))
    evaluate(session, evening(DAYS[-1]))
    every = up_crossings(DAYS[0], DAYS[-1])
    assert [day for _, day, _ in events(session)] == every[::2]
    assert state(session, rule.id, abc).suppressed == len(every) // 2


def test_scoped_rules_watch_each_name_from_the_day_it_came_into_scope(session: Session) -> None:
    held, watched, researched, other = (
        add_instrument(session, f"INE00{n}A01011", symbol)
        for n, symbol in enumerate(("HELD", "WATCH", "CAND", "OTHER"), start=1)
    )
    account = Account(kind=AccountKind.DEMAT, institution="Groww", number="1")
    session.add(account)
    session.flush()
    buy = Transaction(
        account_id=account.id,
        instrument_id=held.id,
        type=TransactionType.BUY,
        source=Source.MANUAL,
        source_ref="t1",
        trade_date=DAYS[120],
        quantity=D(10),
        price=D(110),
        amount=D(1100),
    )
    session.add(buy)
    session.flush()
    session.add(
        Lot(
            account_id=account.id,
            instrument_id=held.id,
            acquired_on=DAYS[120],
            original_quantity=D(10),
            remaining_quantity=D(10),
            unit_cost=D(110),
            transaction_id=buy.id,
        )
    )
    session.add(
        WatchlistEntry(
            instrument_id=watched.id,
            book=WatchlistBook.LONG_TERM,
            origin=WatchlistOrigin.MANUAL,
            added_at=evening(DAYS[150]),
        )
    )
    # On the short-term book, so the long-term watchlist rule does not watch it.
    session.add(
        WatchlistEntry(
            instrument_id=other.id,
            book=WatchlistBook.SHORT_TERM,
            origin=WatchlistOrigin.MANUAL,
            added_at=evening(DAYS[0]),
        )
    )
    session.add(
        Candidate(
            instrument_id=researched.id,
            state=CandidateState.CANDIDATE,
            started_at=evening(DAYS[170]),
            changed_at=evening(DAYS[170]),
        )
    )
    session.flush()
    saved = evening(DAYS[0])
    for scope in (RuleScope.HOLDINGS, RuleScope.WATCHLIST, RuleScope.CANDIDATES):
        store.create(session, cross_rule(None, scope, name=f"Cross, {scope.value}"), now=saved)

    evaluate(session, evening(DAYS[-1]))

    expected = sorted(
        [("HELD", day, 1) for day in up_crossings(DAYS[120], DAYS[-1])]
        + [("WATCH", day, 1) for day in up_crossings(DAYS[150], DAYS[-1])]
        + [("CAND", day, 1) for day in up_crossings(DAYS[170], DAYS[-1])],
        key=lambda event: (event[1], event[0]),
    )
    assert events(session) == expected
    assert {symbol for symbol, _, _ in expected} == {"HELD", "WATCH", "CAND"}
    states = session.scalars(select(AlertRuleState.instrument_id)).all()
    assert other.id not in states

    # A name that leaves the scope loses its state; its events stay.
    entry = session.get_one(WatchlistEntry, watched.id)
    entry.removed_at = evening(DAYS[-1])
    session.flush()
    evaluate(session, evening(DAYS[-1]))
    assert watched.id not in session.scalars(select(AlertRuleState.instrument_id)).all()
    assert events(session) == expected


def test_a_name_with_no_bars_yet_says_so(session: Session) -> None:
    empty = add_instrument(session, "INE009A01011", "EMPTY", sessions=0)
    rule = store.create(session, cross_rule(empty), now=evening(DAYS[0]))
    evaluate(session, evening(DAYS[5]))
    row = state(session, rule.id, empty)
    assert row.evaluated_through is None
    assert row.latest is None
    assert row.latest_reason is not None
    assert "No daily bars" in row.latest_reason


def test_warming_up_is_stored_with_its_reason(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC", sessions=30)
    rule = store.create(
        session,
        cross_rule(abc, condition=Drawdown(threshold_percent=D(10))),
        now=evening(DAYS[0]),
    )
    evaluate(session, evening(DAYS[40]))
    row = state(session, rule.id, abc)
    assert row.latest is None
    assert row.latest_reason == "The peak needs 252 sessions; 30 are stored."
    assert row.phase is RulePhase.ARMED


def trail(session: Session) -> list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]]:
    rows = session.scalars(
        select(AuditLog).where(AuditLog.entity_type == "alert_rule").order_by(AuditLog.id)
    )
    return [(row.action, row.before, row.after) for row in rows]


def test_edits_are_audited_restart_the_rule_and_the_same_values_change_nothing(
    session: Session,
) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC")
    rule = store.create(session, cross_rule(abc), now=evening(DAYS[0]))
    evaluate(session, evening(DAYS[100]))
    before = events(session)

    store.replace(session, rule.id, cross_rule(abc), now=evening(DAYS[100]))
    assert rule.version == 1
    assert [action for action, _, _ in trail(session)] == ["rule_create"]

    edited = store.replace(
        session, rule.id, cross_rule(abc, cooldown_sessions=5), now=evening(DAYS[150])
    )
    assert edited.version == 2
    evaluate(session, evening(DAYS[-1]))
    assert events(session) == before + [
        ("ABC", day, 2) for day in up_crossings(DAYS[150], DAYS[-1])
    ]
    action, old, new = trail(session)[-1]
    assert action == "rule_edit"
    assert old is not None and new is not None
    assert (old["cooldown_sessions"], new["cooldown_sessions"]) == (0, 5)
    assert (old["version"], new["version"]) == (1, 2)

    # Switched off, it is not evaluated and its state goes.
    store.replace(session, rule.id, cross_rule(abc, enabled=False), now=evening(DAYS[-1]))
    evaluate(session, evening(DAYS[-1]))
    assert session.scalar(select(func.count()).select_from(AlertRuleState)) == 0

    store.delete(session, rule.id, now=evening(DAYS[-1]))
    assert trail(session)[-1][0] == "rule_delete"
    assert store.rules(session) == []
    with pytest.raises(RuleNotFoundError):
        store.replace(session, rule.id, cross_rule(abc), now=evening(DAYS[-1]))
    assert len(events(session)) == len(before) + len(up_crossings(DAYS[150], DAYS[-1]))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"name": "  "}, "Give the rule a name"),
        ({"scope": RuleScope.WATCHLIST}, "Name the instrument"),
        ({"cooldown_sessions": 251}, "Keep it from 0 to 250"),
        ({"stop": D(0)}, "above zero"),
        ({"book": WatchlistBook.SHORT_TERM}, "cannot be switched on without a stop"),
    ],
)
def test_a_rule_the_plan_does_not_allow_is_refused(
    session: Session, changes: dict[str, Any], message: str
) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC", sessions=0)
    with pytest.raises(InvalidRuleError, match=message):
        store.create(session, cross_rule(abc, **changes), now=evening(DAYS[0]))


def test_a_short_term_rule_with_a_stop_can_be_switched_on(session: Session) -> None:
    abc = add_instrument(session, "INE000A01011", "ABC", sessions=0)
    rule = store.create(
        session,
        cross_rule(abc, book=WatchlistBook.SHORT_TERM, stop=D("101.5")),
        now=evening(DAYS[0]),
    )
    assert rule.enabled
    assert rule.stop == D("101.5")


def test_each_rules_run_follows_a_daily_bars_run_within_the_hour() -> None:
    rules, bars = JOBS["rules"], JOBS["daily_bars"]
    assert rules.trading_days_only
    slot = rules.trigger.get_next_fire_time(None, datetime(2026, 11, 16, tzinfo=IST))
    for _ in range(10):
        assert slot is not None
        latest_bars = bars.trigger.get_next_fire_time(None, slot - timedelta(hours=1))
        assert latest_bars is not None and latest_bars < slot
        slot = rules.trigger.get_next_fire_time(None, slot + timedelta(seconds=1))
