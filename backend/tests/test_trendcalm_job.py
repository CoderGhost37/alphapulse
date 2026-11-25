"""The trendcalm job: it stores the starting review and a run once, waits for a whole session,
publishes a due review open and closes it when its trade session arrives."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from trendcalm_seed import SIGNAL, market, sessions

from alphapulse.jobs.registry import JOBS
from alphapulse.models import TrendCalmReview, TrendCalmRun
from alphapulse.trendcalm import rule, store

NOW = datetime(2025, 6, 2, 9, 0, tzinfo=UTC)
TRADE = date(2025, 6, 2)


@pytest.fixture
def seeded(clean_ops: Engine) -> dict[int, int]:
    with Session(clean_ops) as session:
        ids = market(session)
        session.commit()
    return ids


def take(engine: Engine) -> int:
    with Session(engine) as session:
        written = store.take(session, NOW)
        session.commit()
        return written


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
    assert all(r.fingerprint == rule.fingerprint() for r in stored)
    first, due = stored
    assert all(m["entry_price"] is not None for m in first.members["rows"])
    assert len(due.members["rows"]) == 2 * rule.SLEEVE_SIZE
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
        row.members = {**row.members, "rows": [{**rows[0], "trend_rank": 999}, *rows[1:]]}
        sessions(session, [TRADE], seeded)
        session.commit()

    take(clean_ops)

    after = reviews(clean_ops)[-1]
    assert after.members["rows"][0]["trend_rank"] == 999
    assert after.published_at == before.published_at
