"""Upstox's holiday list into the NSE calendar. The fixture is Upstox's 2026 answer of 20 Nov
2026, trimmed to six days. Days a test adds are made up.
"""

import copy
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.market_calendar import Calendar, Holiday, SpecialSession
from alphapulse.market_calendar_store import import_holiday_list, load_calendar
from alphapulse.models import MarketCalendarYear, RawArtifact
from alphapulse.models.enums import JobStatus, Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import open_client
from alphapulse.upstox.holidays import load_from

FIXTURE = Path(__file__).parent / "fixtures" / "upstox" / "market-holidays-2026.json"
MORNING = datetime(2026, 11, 20, 7, 30, tzinfo=IST)
JSON = {"Content-Type": "application/json"}

UPSTOX_2026 = {
    date(2026, 1, 15): Holiday(date(2026, 1, 15), "Municipal Corporation Election"),
    date(2026, 2, 1): SpecialSession(
        date(2026, 2, 1),
        "Budget Day Session",
        datetime(2026, 2, 1, 9, 15, tzinfo=IST),
        datetime(2026, 2, 1, 15, 30, tzinfo=IST),
    ),
    date(2026, 11, 8): SpecialSession(
        date(2026, 11, 8),
        "Diwali Laxmi Pujan",
        datetime(2026, 11, 8, 14, 20, tzinfo=IST),
        datetime(2026, 11, 8, 15, 30, tzinfo=IST),
    ),
    date(2026, 11, 10): Holiday(date(2026, 11, 10), "Diwali-Balipratipada"),
    date(2026, 12, 25): Holiday(date(2026, 12, 25), "Christmas"),
}
GUDI_PADWA = date(2026, 3, 19)


def answer() -> dict[str, object]:
    return copy.deepcopy(json.loads(FIXTURE.read_bytes()))


def days(body: dict[str, object]) -> list[dict[str, object]]:
    listed = body["data"]
    assert isinstance(listed, list)
    return listed


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(MORNING + timedelta(days=300)))
        self.body = answer()
        self.paths: list[str] = []

    def serve(self, request: httpx2.Request) -> httpx2.Response:
        self.paths.append(request.url.path)
        return httpx2.Response(200, content=json.dumps(self.body).encode(), headers=JSON)

    def run(self, at: datetime = MORNING) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            with open_client(
                settings, transport=httpx2.MockTransport(self.serve), clock=lambda: at
            ) as client:
                return load_from(context, client, self.store)

        job = JOBS["upstox_holidays"]
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(Job(job.name, "test", job.schedule, body))

    def calendar(self) -> Calendar:
        with Session(self.engine) as session:
            return load_calendar(session)

    def year(self, year: int) -> MarketCalendarYear | None:
        with Session(self.engine) as session:
            return session.get(MarketCalendarYear, year)

    def artifacts(self) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(RawArtifact)) or 0


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def rows(result: RunResult) -> int:
    assert result.status is JobStatus.SUCCEEDED, result.error
    assert result.rows_changed is not None
    return result.rows_changed


def summary(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    (record,) = [r for r in caplog.records if r.getMessage() == "Upstox holidays loaded"]
    return vars(record)


def test_the_job_runs_daily_at_half_past_seven_in_ist_and_catches_up() -> None:
    job = JOBS["upstox_holidays"]
    slot = job.trigger.get_next_fire_time(None, MORNING)
    assert slot is not None
    following = job.trigger.get_next_fire_time(slot, slot + timedelta(seconds=1))
    assert slot.astimezone(IST).strftime("%a %H:%M") == "Fri 07:30"
    assert following == slot + timedelta(days=1)
    assert (job.catch_up, job.trading_days_only) == (timedelta(hours=12), False)


def test_nse_holidays_and_special_sessions_load_and_settlement_holidays_are_skipped(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.holidays"):
        assert rows(harness.run()) == len(UPSTOX_2026)

    calendar = harness.calendar()
    assert dict(calendar.entries) == UPSTOX_2026
    assert calendar.years_missing_holidays(MORNING.date()) == []
    assert calendar.is_open(datetime(2026, 2, 1, 10, 0, tzinfo=IST))
    assert calendar.is_open(datetime(2026, 11, 8, 14, 20, tzinfo=IST))
    assert not calendar.is_open(datetime(2026, 11, 8, 14, 19, tzinfo=IST))
    assert calendar.is_trading_day(GUDI_PADWA)
    assert not calendar.is_trading_day(date(2026, 11, 10))
    loaded = harness.year(2026)
    assert loaded is not None
    assert (loaded.source, loaded.fetched_at) == (Source.UPSTOX, MORNING)
    logged = summary(caplog)
    assert (logged["holidays"], logged["special_sessions"]) == (3, 2)
    assert logged["skipped"] == {"SETTLEMENT_HOLIDAY": 1}
    assert harness.paths == ["/v2/market/holidays"]


def test_a_rerun_on_the_same_answer_writes_nothing_and_a_changed_answer_writes_the_change(
    harness: Harness,
) -> None:
    rows(harness.run())
    assert rows(harness.run(MORNING + timedelta(days=1))) == 0
    loaded = harness.year(2026)
    assert loaded is not None and loaded.fetched_at == MORNING
    assert harness.artifacts() == 1

    harness.body["data"] = [d for d in days(harness.body) if d["date"] != "2026-12-25"]
    assert rows(harness.run(MORNING + timedelta(days=2))) == 1
    assert harness.calendar().is_trading_day(date(2026, 12, 25))
    assert harness.artifacts() == 2


def test_an_entry_that_does_not_close_or_reschedule_nse_is_skipped(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    mcx_only: dict[str, object] = {
        "date": "2026-11-23",
        "description": "test commodity holiday",
        "holiday_type": "TRADING_HOLIDAY",
        "closed_exchanges": ["MCX", "NSCOM"],
        "open_exchanges": [],
    }
    days(harness.body).append(mcx_only)
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.holidays"):
        rows(harness.run())
    assert harness.calendar().is_trading_day(date(2026, 11, 23))
    assert summary(caplog)["skipped"] == {"SETTLEMENT_HOLIDAY": 1, "TRADING_HOLIDAY": 1}


def test_a_year_imported_by_hand_is_not_overwritten(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    by_hand = Holiday(date(2026, 11, 27), "test holiday imported by hand")
    with Session(harness.engine) as session, session.begin():
        import_holiday_list(session, 2026, [by_hand], Source.MANUAL, MORNING)

    assert rows(harness.run(MORNING + timedelta(hours=1))) == 0
    assert dict(harness.calendar().entries) == {by_hand.day: by_hand}
    loaded = harness.year(2026)
    assert loaded is not None and loaded.source == Source.MANUAL
    (warning,) = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert (vars(warning)["year"], vars(warning)["source"]) == (2026, Source.MANUAL)


def test_each_year_in_the_answer_loads_on_its_own(harness: Harness) -> None:
    next_year: dict[str, object] = {
        "date": "2027-01-26",
        "description": "test holiday next year",
        "holiday_type": "TRADING_HOLIDAY",
        "closed_exchanges": ["NSE", "BSE"],
        "open_exchanges": [],
    }
    days(harness.body).append(next_year)
    assert rows(harness.run()) == len(UPSTOX_2026) + 1
    december = date(2026, 12, 1)
    assert harness.calendar().years_missing_holidays(december) == []
    assert not harness.calendar().is_trading_day(date(2027, 1, 26))


def nse_hours(day: dict[str, object]) -> dict[str, object]:
    opened = day["open_exchanges"]
    assert isinstance(opened, list)
    (hours,) = [h for h in opened if h["exchange"] == "NSE"]
    assert isinstance(hours, dict)
    return hours


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(closed_exchanges=["NSE"]), "both closed and open"),
        # 12:50 IST the day before, so the session would start on another day.
        (lambda d: nse_hours(d).update(start_time=1794036000000), "opens NSE"),
        (lambda d: d.pop("date"), "date None is not text"),
        (lambda d: nse_hours(d).update(start_time="14:20"), "epoch milliseconds"),
    ],
    ids=["closed and open", "opens on another day", "no date", "time as text"],
)
def test_an_answer_in_another_shape_fails_the_run_and_writes_nothing(
    harness: Harness, change: Callable[[dict[str, object]], object], message: str
) -> None:
    (diwali,) = [d for d in days(harness.body) if d["date"] == "2026-11-08"]
    change(diwali)
    result = harness.run()
    assert result.status is JobStatus.FAILED
    assert message in (result.error or "")
    assert harness.calendar().entries == {}
    assert harness.year(2026) is None


def test_an_empty_answer_loads_no_year(harness: Harness) -> None:
    harness.body["data"] = []
    assert rows(harness.run(datetime(2027, 1, 2, 7, 30, tzinfo=UTC))) == 0
    assert harness.year(2027) is None
