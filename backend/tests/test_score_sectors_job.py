from datetime import UTC, datetime, timedelta

from conftest import FakeClock
from scoring_seed import NOW, add_all_activity, add_themes
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.models import Theme
from alphapulse.models.enums import JobStatus
from alphapulse.scoring.runs import runs, take_run

JOB = JOBS["score_sectors"]


def seed(engine: Engine) -> None:
    with Session(engine) as session:
        add_themes(session)
        add_all_activity(session)
        session.commit()


def change_a_theme(engine: Engine, strength: int) -> None:
    with Session(engine) as session:
        session.scalars(select(Theme).where(Theme.title == "Crude spike")).one().strength = strength
        session.commit()


def run_at(engine: Engine, moment: datetime) -> int | None:
    result = Runner(engine, clock=FakeClock(moment, step=timedelta(0))).run_now(JOB)
    assert result.status is JobStatus.SUCCEEDED
    return result.rows_changed


def test_it_fires_on_saturday_and_sunday_mornings_ist() -> None:
    friday = datetime(2026, 11, 27, 12, 0, tzinfo=IST)
    fires = []
    moment = friday
    for _ in range(3):
        moment = JOB.trigger.get_next_fire_time(None, moment + timedelta(microseconds=1))
        fires.append(moment)

    assert fires == [
        datetime(2026, 11, 28, 9, 30, tzinfo=IST),
        datetime(2026, 11, 29, 9, 30, tzinfo=IST),
        datetime(2026, 12, 5, 9, 30, tzinfo=IST),
    ]
    assert [fire.strftime("%A") for fire in fires] == ["Saturday", "Sunday", "Saturday"]


def test_it_takes_one_run_a_month(clean_ops: Engine) -> None:
    seed(clean_ops)

    assert run_at(clean_ops, NOW) == 1 + 7 + 120 + 24
    change_a_theme(clean_ops, -2)
    assert run_at(clean_ops, NOW + timedelta(days=1)) == 0
    next_month = datetime(2026, 12, 5, 9, 30, tzinfo=IST)
    assert run_at(clean_ops, next_month) == 152

    with Session(clean_ops) as session:
        listed = runs(session)
    assert [(item.taken_at, item.by_schedule) for item in listed] == [
        (next_month, True),
        (NOW, True),
    ]


def test_a_run_taken_by_hand_counts_for_the_month(clean_ops: Engine) -> None:
    seed(clean_ops)
    with Session(clean_ops) as session:
        take_run(session, now=NOW)
        session.commit()
    change_a_theme(clean_ops, -2)

    assert run_at(clean_ops, NOW + timedelta(days=2)) == 0


def test_the_month_is_the_ist_month(clean_ops: Engine) -> None:
    seed(clean_ops)
    # 23:00 UTC on 30 Nov is 04:30 IST on 1 Dec.
    late_november_utc = datetime(2026, 11, 30, 23, 0, tzinfo=UTC)
    with Session(clean_ops) as session:
        take_run(session, now=NOW)
        session.commit()
    change_a_theme(clean_ops, -2)

    assert run_at(clean_ops, late_november_utc) == 152


def test_nothing_changed_since_last_month_writes_nothing(clean_ops: Engine) -> None:
    seed(clean_ops)
    assert run_at(clean_ops, NOW) == 152

    assert run_at(clean_ops, datetime(2026, 12, 5, 9, 30, tzinfo=IST)) == 0
    with Session(clean_ops) as session:
        assert len(runs(session)) == 1
