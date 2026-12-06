"""The trendcalm job, which runs each trend rule: it stores the starting review and a run
once, waits for a whole session, publishes a due review open and closes it when its trade
session arrives. Each rule keeps its own reviews and runs, and one failing leaves the other
alone."""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session
from trendcalm_seed import SIGNAL, isin, market, sessions, weekdays

from alphapulse.jobs.job import JobContext, log_failure
from alphapulse.jobs.registry import JOBS
from alphapulse.models import CorporateAction, PriceBar, TrendCalmReview, TrendCalmRun
from alphapulse.models.enums import CorporateActionType, Source
from alphapulse.trendcalm import backtest, rule, store

NOW = datetime(2025, 6, 2, 9, 0, tzinfo=UTC)
TRADE = date(2025, 6, 2)


@pytest.fixture
def seeded(clean_ops: Engine) -> dict[int, int]:
    with Session(clean_ops) as session:
        ids = market(session)
        session.commit()
    return ids


def take(engine: Engine) -> int:
    return store.take(engine, NOW, [rule.TREND20])


def reviews(engine: Engine) -> list[TrendCalmReview]:
    with Session(engine) as session:
        return list(session.scalars(select(TrendCalmReview).order_by(TrendCalmReview.trade_date)))


def runs(engine: Engine) -> list[tuple[date, bool]]:
    with Session(engine) as session:
        return [
            (row.last_session, row.restated)
            for row in session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id))
        ]


def test_the_job_is_hourly_after_the_daily_bars() -> None:
    job = JOBS["trendcalm"]

    assert job.schedule == "12 * * * *"
    assert not job.blocks_picks


def test_with_no_bars_the_job_writes_nothing(clean_ops: Engine) -> None:
    assert take(clean_ops) == 0
    assert runs(clean_ops) == []


def test_the_first_run_stores_the_latest_review_publishes_the_due_one_open_and_a_run(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    assert take(clean_ops) == 3

    stored = reviews(clean_ops)
    assert [(r.signal_date, r.trade_date, r.open) for r in stored] == [
        (date(2024, 11, 29), date(2024, 12, 2), False),
        (SIGNAL, TRADE, True),
    ]
    assert all(r.fingerprint == rule.fingerprint(rule.TREND20) for r in stored)
    first, due = stored
    assert all(m["entry_price"] is not None for m in first.members["rows"])
    assert len(due.members["rows"]) == rule.SLOTS
    entered = [m for m in due.members["rows"] if m["entered"] == TRADE.isoformat()]
    assert [m["entry_price"] for m in entered] == [None] * len(entered)
    assert {m["isin"] for m in entered} == set(due.entrants["rows"])
    assert runs(clean_ops) == [(SIGNAL, False)]


def test_a_second_run_on_the_same_session_writes_nothing(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)

    assert take(clean_ops) == 0
    assert len(runs(clean_ops)) == 1


def test_a_half_stored_session_waits_and_a_whole_one_closes_the_open_review(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded, only=range(1, 31))
        session.commit()

    assert take(clean_ops) == 0

    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded, only=range(31, 41), index=False)
        session.commit()

    assert take(clean_ops) == 2
    due = reviews(clean_ops)[-1]
    assert not due.open
    assert all(m["entry_price"] is not None for m in due.members["rows"])
    assert [day for day, _ in runs(clean_ops)] == [SIGNAL, TRADE]


def test_a_stored_review_is_never_recomputed(clean_ops: Engine, seeded: dict[int, int]) -> None:
    take(clean_ops)
    before = reviews(clean_ops)[-1]
    with Session(clean_ops) as session:
        row = session.get(TrendCalmReview, before.id)
        assert row is not None
        rows = row.members["rows"]
        row.members = {**row.members, "rows": [{**rows[0], "rank": 999}, *rows[1:]]}
        sessions(session, [TRADE], seeded)
        session.commit()

    take(clean_ops)

    after = reviews(clean_ops)[-1]
    assert after.members["rows"][0]["rank"] == 999
    assert after.published_at == before.published_at


def test_a_review_is_not_published_from_a_partly_stored_signal_session(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        ids = market(session, last=date(2025, 5, 29))
        sessions(session, [SIGNAL], ids, only=range(1, 31))
        # Two whole sessions after it, so the latest whole session is past the signal.
        sessions(session, [TRADE, date(2025, 6, 3)], ids)
        session.commit()

    take(clean_ops)

    assert [r.trade_date for r in reviews(clean_ops)] == [date(2024, 12, 2)]
    with Session(clean_ops) as session:
        run = session.scalars(select(TrendCalmRun)).one()
        assert run.record["waiting"] == {
            "signal_date": "2025-05-30",
            "trade_date": "2025-06-02",
            "prices_of": "2025-05-30",
        }
        sessions(session, [SIGNAL], ids, only=range(31, 41), index=False)
        session.commit()

    take(clean_ops)

    assert [(r.trade_date, r.open) for r in reviews(clean_ops)] == [
        (date(2024, 12, 2), False),
        (TRADE, False),
    ]
    with Session(clean_ops) as session:
        run = session.scalars(select(TrendCalmRun)).one()
        assert run.record["waiting"] is None


def test_a_session_after_an_empty_one_is_not_whole(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded, only=[])
        sessions(session, [date(2025, 6, 3)], seeded, only=[1])
        stocks = store.universe(session)

        assert store.latest_session(session, stocks) == SIGNAL


def test_an_open_review_is_closed_before_the_next_is_worked_out(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        sessions(session, weekdays(TRADE, date(2025, 12, 2)), seeded)
        session.commit()

    take(clean_ops)

    stored = reviews(clean_ops)
    assert [r.trade_date for r in stored] == [date(2024, 12, 2), TRADE, date(2025, 12, 1)]
    june, december = stored[1], stored[2]
    assert not june.open
    entry = {m["isin"]: m["entry_price"] for m in june.members["rows"]}
    carried = [m for m in december.members["rows"] if m["entered"] == TRADE.isoformat()]
    assert [m["entry_price"] for m in carried] == [entry[m["isin"]] for m in carried]
    assert None not in [m["entry_price"] for m in carried]


def test_a_failed_record_keeps_the_published_review_and_the_last_good_run(
    clean_ops: Engine, seeded: dict[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded)
        session.commit()

    def broken(*_: object) -> dict[str, object]:
        raise RuntimeError("the record broke")

    monkeypatch.setattr(backtest, "record", broken)
    with pytest.raises(RuntimeError, match="the record broke"):
        take(clean_ops)

    assert not reviews(clean_ops)[-1].open
    assert runs(clean_ops) == [(SIGNAL, False)]


def test_the_first_review_stored_is_marked_as_the_starting_point(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)

    assert [r.starting_point for r in reviews(clean_ops)] == [True, False]


def test_a_review_under_a_new_rule_starts_from_the_stored_members(
    clean_ops: Engine, seeded: dict[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        june = session.scalars(
            select(TrendCalmReview).where(TrendCalmReview.trade_date == TRADE)
        ).one()
        held = {m["isin"] for m in june.members["rows"]}
        outsider = next(isin(k) for k in seeded if isin(k) not in held)
        rows = june.members["rows"]
        swapped = {**rows[0], "isin": outsider}
        june.members = {**june.members, "rows": [swapped, *rows[1:]]}
        sessions(session, weekdays(TRADE, date(2025, 12, 1)), seeded)
        session.commit()
    monkeypatch.setattr(rule, "RULE_VERSION", rule.RULE_VERSION + 1)

    take(clean_ops)

    december = reviews(clean_ops)[-1]
    assert december.trade_date == date(2025, 12, 1)
    assert december.fingerprint == rule.fingerprint(rule.TREND20)
    named = {m["isin"] for m in december.members["rows"]} | {
        x["isin"] for x in december.leavers["rows"]
    }
    assert outsider in named
    assert rows[0]["isin"] not in {x["isin"] for x in december.leavers["rows"]}


def test_restated_prices_leave_a_stored_review_as_it_was_apart_from_the_open_fill(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    before = reviews(clean_ops)[-1]
    with Session(clean_ops) as session:
        session.execute(
            update(PriceBar)
            .where(PriceBar.instrument_id.in_(list(seeded.values())[:20]))
            .values(
                close=PriceBar.close * 3,
                high=PriceBar.high * 3,
                low=PriceBar.low * 3,
                open=PriceBar.open * 3,
            )
        )
        sessions(session, [TRADE], seeded)
        session.commit()

    take(clean_ops)

    after = reviews(clean_ops)[-1]
    unfilled = [{**m, "entry_price": None} for m in after.members["rows"]]
    assert unfilled == [{**m, "entry_price": None} for m in before.members["rows"]]
    assert (after.leavers, after.entrants) == (before.leavers, before.entrants)
    assert not after.open


def test_only_the_newest_runs_are_kept(clean_ops: Engine, seeded: dict[int, int]) -> None:
    take(clean_ops)
    for day in weekdays(TRADE, date(2025, 6, 5)):
        with Session(clean_ops) as session:
            sessions(session, [day], seeded)
            session.commit()
        take(clean_ops)

    assert [day for day, _ in runs(clean_ops)] == [
        date(2025, 6, 3),
        date(2025, 6, 4),
        date(2025, 6, 5),
    ][-store.RUNS_KEPT :]


def test_a_demerger_confirmed_after_a_review_changes_the_record_not_the_review(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    before = reviews(clean_ops)
    with Session(clean_ops) as session:
        session.add(
            CorporateAction(
                instrument_id=seeded[1],
                type=CorporateActionType.DEMERGER,
                ex_date=date(2025, 1, 6),
                ratio_from=1,
                ratio_to=1,
                confirmed_at=NOW,
                source=Source.MANUAL,
                child_instrument_id=seeded[2],
                cost_share_percent=Decimal(30),
            )
        )
        sessions(session, [TRADE], seeded)
        session.commit()

    take(clean_ops)

    after = reviews(clean_ops)
    assert [(r.trade_date, r.members["rows"], r.leavers, r.entrants) for r in after[:1]] == [
        (r.trade_date, r.members["rows"], r.leavers, r.entrants) for r in before[:1]
    ]
    assert [m["isin"] for m in after[1].members["rows"]] == [
        m["isin"] for m in before[1].members["rows"]
    ]
    with Session(clean_ops) as session:
        newest = session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id.desc())).first()
        assert newest is not None
        assert newest.record["fixes"]["demergers"] == 1


def test_no_review_is_published_from_a_half_stored_day_after_a_half_stored_day(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        ids = market(session, last=date(2025, 5, 28))
        sessions(session, [date(2025, 5, 29)], ids, only=range(1, 21))
        sessions(session, [SIGNAL], ids, only=range(1, 20))
        sessions(session, [TRADE, date(2025, 6, 3)], ids)
        session.commit()

    take(clean_ops)

    assert [r.trade_date for r in reviews(clean_ops)] == [date(2024, 12, 2)]


def test_no_review_is_published_when_other_stocks_fill_in_for_missing_ones(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        ids = market(session, last=date(2025, 5, 29), stocks=44)
        # Four members with no bars until the signal session stand in for four that miss it.
        session.execute(
            delete(PriceBar).where(PriceBar.instrument_id.in_([ids[k] for k in (41, 42, 43, 44)]))
        )
        sessions(session, [SIGNAL], ids, only=[*range(1, 38), 41, 42, 43, 44])
        sessions(session, [TRADE, date(2025, 6, 3)], ids)
        session.commit()

    take(clean_ops)

    assert [r.trade_date for r in reviews(clean_ops)] == [date(2024, 12, 2)]


def test_an_open_review_with_a_partial_trade_session_holds_back_the_next_until_backfilled(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded, only=range(1, 31))
        sessions(session, weekdays(date(2025, 6, 3), date(2025, 12, 2)), seeded)
        session.commit()

    take(clean_ops)

    assert [(r.trade_date, r.open) for r in reviews(clean_ops)] == [
        (date(2024, 12, 2), False),
        (TRADE, True),
    ]
    with Session(clean_ops) as session:
        run = session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id.desc())).first()
        assert run is not None
        assert run.record["waiting"] == {
            "signal_date": "2025-05-30",
            "trade_date": "2025-06-02",
            "prices_of": "2025-06-02",
        }
        sessions(session, [TRADE], seeded, only=range(31, 41), index=False)
        session.commit()

    take(clean_ops)

    assert [(r.trade_date, r.open) for r in reviews(clean_ops)] == [
        (date(2024, 12, 2), False),
        (TRADE, False),
        (date(2025, 12, 1), False),
    ]


def test_a_stored_run_does_not_hide_a_backfilled_trade_session(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    take(clean_ops)
    with Session(clean_ops) as session:
        sessions(session, [TRADE], seeded, only=range(1, 31))
        sessions(session, weekdays(date(2025, 6, 3), date(2025, 6, 5)), seeded)
        session.commit()
    take(clean_ops)
    with Session(clean_ops) as session:
        # A run for the latest session that does not say it waits: only the open review does.
        run = session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id.desc())).first()
        assert run is not None
        run.record = {**run.record, "waiting": None}
        sessions(session, [TRADE], seeded, only=range(31, 41), index=False)
        session.commit()

    take(clean_ops)

    assert not reviews(clean_ops)[-1].open


def test_the_latest_session_sees_the_same_recent_peak_as_the_coverage_test(
    clean_ops: Engine, seeded: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        sessions(session, weekdays(TRADE, date(2025, 6, 25)), seeded, only=range(1, 31))
        stocks = store.universe(session)

        assert store.latest_session(session, stocks) == SIGNAL


def test_a_review_stored_open_after_downtime_holds_back_the_next_until_backfilled(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        ids = market(session, last=date(2025, 5, 29))
        session.commit()
    take(clean_ops)
    assert [r.trade_date for r in reviews(clean_ops)] == [date(2024, 12, 2)]
    with Session(clean_ops) as session:
        sessions(session, [SIGNAL], ids)
        sessions(session, [TRADE], ids, only=range(1, 31))
        sessions(session, weekdays(date(2025, 6, 3), date(2025, 12, 2)), ids)
        session.commit()

    take(clean_ops)

    assert [(r.trade_date, r.open) for r in reviews(clean_ops)] == [
        (date(2024, 12, 2), False),
        (TRADE, True),
    ]
    with Session(clean_ops) as session:
        sessions(session, [TRADE], ids, only=range(31, 41), index=False)
        session.commit()

    take(clean_ops)

    assert [(r.trade_date, r.open) for r in reviews(clean_ops)] == [
        (date(2024, 12, 2), False),
        (TRADE, False),
        (date(2025, 12, 1), False),
    ]


def test_a_missing_last_session_of_the_month_holds_the_review_until_its_bar_arrives(
    clean_ops: Engine,
) -> None:
    with Session(clean_ops) as session:
        ids = market(session, last=date(2025, 5, 28))
        session.commit()
    take(clean_ops)
    with Session(clean_ops) as session:
        # 30 May, the last session of May by the calendar, has no bar yet.
        sessions(session, [date(2025, 5, 29), TRADE, date(2025, 6, 3), date(2025, 6, 4)], ids)
        session.commit()

    take(clean_ops)

    assert [r.trade_date for r in reviews(clean_ops)] == [date(2024, 12, 2)]
    with Session(clean_ops) as session:
        run = session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id.desc())).first()
        assert run is not None
        assert run.record["waiting"]["prices_of"] == "2025-05-30"
        sessions(session, [SIGNAL], ids)
        session.commit()

    take(clean_ops)

    assert [(r.signal_date, r.trade_date) for r in reviews(clean_ops)] == [
        (date(2024, 11, 29), date(2024, 12, 2)),
        (SIGNAL, TRADE),
    ]


def test_an_open_review_whose_trade_date_is_still_to_come_is_not_a_wait(
    clean_ops: Engine, seeded: dict[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    take(clean_ops)
    # A run that is not skipped, here under a new rule version, finds the review still open
    # before its trade session.
    monkeypatch.setattr(rule, "RULE_VERSION", rule.RULE_VERSION + 1)

    take(clean_ops)

    with Session(clean_ops) as session:
        run = session.scalars(select(TrendCalmRun).order_by(TrendCalmRun.id.desc())).first()
        assert run is not None
        assert run.record["waiting"] is None
    assert take(clean_ops) == 0


@pytest.fixture
def wide(clean_ops: Engine) -> dict[int, int]:
    """Enough members that some are below the 100 most traded, where the midcap rule picks."""
    with Session(clean_ops) as session:
        ids = market(session, stocks=130)
        session.commit()
    return ids


def take_all(engine: Engine) -> int:
    return store.take(engine, NOW, rule.RULES.values())


def of(engine: Engine, spec: rule.RuleSpec) -> list[TrendCalmReview]:
    with Session(engine) as session:
        return store.stored_reviews(session, spec)


def runs_of(engine: Engine, spec: rule.RuleSpec) -> list[date]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(TrendCalmRun.last_session)
                .where(TrendCalmRun.rule == spec.key)
                .order_by(TrendCalmRun.id)
            )
        )


def test_the_job_stores_each_rules_reviews_on_the_same_dates_and_a_run_for_each(
    clean_ops: Engine, wide: dict[int, int]
) -> None:
    with Session(clean_ops) as session:
        context = JobContext(
            run_id=0, session=session, started_at=NOW, scheduled_for=None, on_failure=log_failure
        )
        assert JOBS["trendcalm"].run(context) == 6

    held = {}
    for spec in rule.RULES.values():
        stored = of(clean_ops, spec)
        assert [(r.signal_date, r.trade_date, r.open, r.starting_point) for r in stored] == [
            (date(2024, 11, 29), date(2024, 12, 2), False, True),
            (SIGNAL, TRADE, True, False),
        ]
        assert all(r.fingerprint == rule.fingerprint(spec) for r in stored)
        assert runs_of(clean_ops, spec) == [SIGNAL]
        held[spec.key] = {m["isin"] for m in stored[-1].members["rows"]}
    assert all(held.values())
    assert not held["trend20"] & held["midcap20"]


def test_the_midcap_rule_picks_only_below_the_hundred_most_traded(
    clean_ops: Engine, wide: dict[int, int]
) -> None:
    take_all(clean_ops)

    with Session(clean_ops) as session:
        stocks = store.universe(session)
        found = store.market(session, stocks, SIGNAL)
    eligible = found.measures[max(found.measures)]
    top = {m.isin for m in sorted(eligible, key=lambda m: (-m.traded, m.isin))[:100]}
    midcap = of(clean_ops, rule.MIDCAP20)[-1]

    rows = midcap.members["rows"]
    assert midcap.universe_size == len(eligible) - 100
    assert not top & set(midcap.entrants["rows"])
    # A member that has since risen into the hundred stays only as a young winner.
    assert all(m["rank"] is None and m["kept_young"] for m in rows if m["isin"] in top)
    assert any(m["isin"] not in top for m in rows)
    assert of(clean_ops, rule.TREND20)[-1].universe_size == len(eligible) * 60 // 100


def test_a_rule_that_fails_leaves_the_other_rule_its_run_and_fails_the_job(
    clean_ops: Engine, wide: dict[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    record = backtest.record

    def broken(found: backtest.Inputs, reviews: Sequence[rule.Review]) -> dict[str, object]:
        if found.spec == rule.TREND20:
            raise RuntimeError("the record broke")
        return record(found, reviews)

    monkeypatch.setattr(backtest, "record", broken)
    with pytest.raises(store.RuleFailedError, match=r"^Trend 20: RuntimeError: the record broke$"):
        take_all(clean_ops)

    assert runs_of(clean_ops, rule.TREND20) == []
    assert runs_of(clean_ops, rule.MIDCAP20) == [SIGNAL]
    assert len(of(clean_ops, rule.TREND20)) == 2

    monkeypatch.undo()

    assert take_all(clean_ops) == 1
    assert runs_of(clean_ops, rule.TREND20) == [SIGNAL]
    assert runs_of(clean_ops, rule.MIDCAP20) == [SIGNAL]


def test_each_rule_keeps_its_own_newest_runs(clean_ops: Engine, wide: dict[int, int]) -> None:
    take_all(clean_ops)
    for day in weekdays(TRADE, date(2025, 6, 5)):
        with Session(clean_ops) as session:
            sessions(session, [day], wide)
            session.commit()
        take_all(clean_ops)

    kept = [date(2025, 6, 3), date(2025, 6, 4), date(2025, 6, 5)][-store.RUNS_KEPT :]
    assert runs_of(clean_ops, rule.TREND20) == kept
    assert runs_of(clean_ops, rule.MIDCAP20) == kept
