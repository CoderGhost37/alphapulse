"""The System screen's view of jobs and the calendar, through HTTP."""

from collections.abc import Iterator
from datetime import datetime

import pytest
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models.enums import Source
from alphapulse.settings import Settings

# Monday 16 Nov 2026, 10:02 IST.
NOW = datetime(2026, 11, 16, 10, 2, tzinfo=IST)


@pytest.fixture
def client(clean_ops: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(), clock=lambda: NOW)) as client:
        yield client


def by_name(client: TestClient) -> dict[str, dict[str, object]]:
    response = client.get("/api/jobs")
    assert response.status_code == 200
    return {job["name"]: job for job in response.json()}


def test_jobs_list_every_registered_job_with_its_next_run_in_ist(client: TestClient) -> None:
    jobs = by_name(client)
    assert set(jobs) == set(JOBS)
    heartbeat = jobs["heartbeat"]
    assert heartbeat["schedule"] == "*/5 * * * *"
    assert heartbeat["timezone"] == "Asia/Kolkata"
    assert heartbeat["next_run_at"] == "2026-11-16T10:05:00+05:30"
    assert (heartbeat["last_run"], heartbeat["pending_run_id"]) == (None, None)


def test_a_job_shows_its_last_run_duration_rows_and_error(
    client: TestClient, clean_ops: Engine
) -> None:
    runner = Runner(clean_ops, clock=FakeClock(NOW))
    runner.run_now(JOBS["heartbeat"])

    def fails(context: JobContext) -> int:
        raise RuntimeError("AMFI file was empty")

    failing = Job("heartbeat", "test stand-in", "*/5 * * * *", fails)
    runner.run_now(failing)

    heartbeat = by_name(client)["heartbeat"]
    last_run = heartbeat["last_run"]
    assert isinstance(last_run, dict)
    assert last_run["status"] == "failed"
    assert last_run["error"] == "RuntimeError: AMFI file was empty"
    assert last_run["duration_seconds"] == 1.0
    assert heartbeat["last_succeeded_at"] == "2026-11-16T10:02:01+05:30"


def test_a_requested_run_waits_for_the_worker_and_repeats_join_it(client: TestClient) -> None:
    first = client.post("/api/jobs/heartbeat/runs")
    second = client.post("/api/jobs/heartbeat/runs")

    assert first.status_code == 202
    assert first.json()["status"] == "pending"
    assert first.json()["trigger"] == "manual"
    assert second.json()["id"] == first.json()["id"]
    assert by_name(client)["heartbeat"]["pending_run_id"] == first.json()["id"]
    assert client.post("/api/jobs/no_such_job/runs").status_code == 404


def test_run_history_pages_from_newest_to_oldest(client: TestClient, clean_ops: Engine) -> None:
    runner = Runner(clean_ops, clock=FakeClock(NOW))
    ids = [runner.run_now(JOBS["heartbeat"]).run_id for _ in range(3)]

    first = client.get("/api/jobs/heartbeat/runs", params={"limit": 2}).json()
    rest = client.get(
        "/api/jobs/heartbeat/runs", params={"limit": 2, "before": first["next_before"]}
    ).json()

    assert [run["id"] for run in first["runs"]] == [ids[2], ids[1]]
    assert [run["id"] for run in rest["runs"]] == [ids[0]]
    assert rest["next_before"] is None
    assert client.get("/api/jobs/no_such_job/runs").status_code == 404


def test_calendar_warns_when_this_years_holidays_are_missing(client: TestClient) -> None:
    status = client.get("/api/calendar").json()

    assert status["today"] == "2026-11-16"
    assert status["is_trading_day"] is True
    assert status["market_open"] is True
    assert status["next_session"]["opens_at"] == "2026-11-16T09:15:00+05:30"
    assert status["previous_trading_day"] == "2026-11-13"
    assert [(y["year"], y["loaded"]) for y in status["holiday_lists"]] == [
        (2026, False),
        (2027, False),
    ]
    assert status["warnings"] == [
        "No holiday list is loaded for 2026. Until one is imported, every weekday counts as a "
        "trading day."
    ]


def test_calendar_reflects_a_loaded_year_and_a_holiday_entered_by_hand(
    client: TestClient, clean_ops: Engine
) -> None:
    with Session(clean_ops) as session:
        friday = Holiday(datetime(2026, 11, 13).date(), "test holiday")  # noqa: DTZ001
        import_holiday_list(session, 2026, [friday], Source.UPSTOX, NOW)
        session.commit()

    entered = client.put(
        "/api/calendar/days/2026-11-16", json={"kind": "holiday", "description": "test holiday"}
    )
    status = client.get("/api/calendar").json()

    assert entered.status_code == 200
    assert entered.json()["source"] == "manual"
    assert status["warnings"] == []
    assert status["holiday_lists"][0]["source"] == "upstox"
    assert (status["is_trading_day"], status["market_open"]) == (False, False)
    assert status["next_session"]["day"] == "2026-11-17"
    assert status["previous_trading_day"] == "2026-11-12"

    assert client.delete("/api/calendar/days/2026-11-16").status_code == 204
    assert client.delete("/api/calendar/days/2026-11-16").status_code == 404
    assert client.get("/api/calendar").json()["is_trading_day"] is True


def test_a_special_session_is_entered_in_ist_and_must_have_both_times(
    client: TestClient,
) -> None:
    muhurat = {"kind": "special_session", "description": "test muhurat"}
    entered = client.put(
        "/api/calendar/days/2026-11-09", json={**muhurat, "opens": "18:00", "closes": "19:00"}
    )

    assert entered.status_code == 200
    assert entered.json()["opens_at"] == "2026-11-09T18:00:00+05:30"
    missing_close = client.put("/api/calendar/days/2026-11-09", json={**muhurat, "opens": "18:00"})
    assert missing_close.status_code == 422


def test_openapi_lists_the_system_routes(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/jobs", "/api/jobs/{name}/runs", "/api/calendar"} <= set(paths)
    assert {"get", "post"} <= set(paths["/api/jobs/{name}/runs"])
