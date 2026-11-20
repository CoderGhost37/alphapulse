"""The System screen's view of jobs, the calendar, raw files and the audit log, through HTTP."""

import hashlib
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest
from amfi_workbook import JUN_2026, book
from amfi_workbook import workbook as amfi_workbook
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from pink_workbook import WORKBOOK_URL, workbook
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner
from alphapulse.market_calendar import Holiday
from alphapulse.market_calendar_store import import_holiday_list
from alphapulse.models import AuditLog
from alphapulse.models.enums import Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.settings import Settings

# Monday 16 Nov 2026, 10:02 IST.
NOW = datetime(2026, 11, 16, 10, 2, tzinfo=IST)


@pytest.fixture
def client(clean_ops: Engine) -> Iterator[TestClient]:
    with api_client(create_app(Settings(), clock=lambda: NOW)) as client:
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


SECRET = b"Authorization: Bearer abc.def\nprice=101.5\n"


def stored(engine: Engine, root: Path, source: Source, name: str, content: bytes, kind: str) -> int:
    with Session(engine) as session:
        artifact = RawStore(root).put(
            session,
            source=source,
            name=name,
            content=content,
            content_type=kind,
            fetched_at=NOW,
        )
        session.commit()
    return artifact.id


@pytest.fixture
def files(clean_ops: Engine, tmp_path: Path) -> Iterator[tuple[TestClient, Path]]:
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=lambda: NOW)) as client:
        yield client, tmp_path


@pytest.mark.parametrize(
    ("name", "kind", "download"),
    [
        (WORKBOOK_URL, XLSX_MEDIA_TYPE, "CMO-Historical-Data-Monthly.xlsx"),
        (
            WORKBOOK_URL,
            f"{XLSX_MEDIA_TYPE.upper()}; charset=binary",
            "CMO-Historical-Data-Monthly.xlsx",
        ),
        ('https://thedocs.worldbank.org/a/..b "c".xlsx?v=1', XLSX_MEDIA_TYPE, "b__c_.xlsx"),
        ("https://thedocs.worldbank.org/a/", XLSX_MEDIA_TYPE, "raw-artifact-1.xlsx"),
    ],
    ids=["workbook", "type-with-parameters", "odd-name", "no-name"],
)
def test_a_world_bank_workbook_downloads_as_its_exact_bytes(
    files: tuple[TestClient, Path], clean_ops: Engine, name: str, kind: str, download: str
) -> None:
    client, root = files
    content = workbook()
    artifact_id = stored(clean_ops, root, Source.WORLD_BANK, name, content, kind)

    response = client.get(f"/api/raw-artifacts/{artifact_id}/content")

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["x-raw-sha256"] == hashlib.sha256(content).hexdigest()
    assert response.headers["content-type"] == XLSX_MEDIA_TYPE
    assert response.headers["content-disposition"] == f'attachment; filename="{download}"'


def test_an_amfi_market_cap_list_downloads_as_its_exact_bytes(
    files: tuple[TestClient, Path], clean_ops: Engine
) -> None:
    client, root = files
    content = amfi_workbook(book(JUN_2026).first(260))
    name = "AverageMarketCapitalization30Jun2026.xlsx"
    artifact_id = stored(clean_ops, root, Source.AMFI, name, content, XLSX_MEDIA_TYPE)

    response = client.get(f"/api/raw-artifacts/{artifact_id}/content")

    assert response.content == content
    assert response.headers["x-raw-sha256"] == hashlib.sha256(content).hexdigest()
    assert response.headers["content-type"] == XLSX_MEDIA_TYPE
    assert response.headers["content-disposition"] == f'attachment; filename="{name}"'


@pytest.mark.parametrize(
    ("source", "kind"),
    [
        (Source.UPSTOX, XLSX_MEDIA_TYPE),
        (Source.WORLD_BANK, "application/octet-stream"),
        (Source.WORLD_BANK, "text/plain"),
        (Source.AMFI, "text/plain"),
        (Source.AMFI, "application/octet-stream"),
        (Source.NSE_INDICES, XLSX_MEDIA_TYPE),
    ],
    ids=[
        "broker-workbook",
        "world-bank-unknown-binary",
        "world-bank-text",
        "amfi-nav-text",
        "amfi-unknown-binary",
        "nse-workbook",
    ],
)
def test_any_other_file_is_shown_as_redacted_text(
    files: tuple[TestClient, Path], clean_ops: Engine, source: Source, kind: str
) -> None:
    client, root = files
    artifact_id = stored(clean_ops, root, source, "file.xlsx", SECRET, kind)

    response = client.get(f"/api/raw-artifacts/{artifact_id}/content")

    assert response.text == "Authorization: [REDACTED]\nprice=101.5\n"
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["x-raw-sha256"] == hashlib.sha256(SECRET).hexdigest()
    assert "content-disposition" not in response.headers


def test_openapi_describes_the_raw_file_as_text_or_a_workbook(client: TestClient) -> None:
    route = client.get("/openapi.json").json()["paths"]["/api/raw-artifacts/{artifact_id}/content"]

    assert set(route["get"]["responses"]["200"]["content"]) == {"text/plain", XLSX_MEDIA_TYPE}


def test_a_listed_artifact_says_whether_it_downloads_as_its_exact_bytes(
    files: tuple[TestClient, Path], clean_ops: Engine
) -> None:
    client, root = files
    workbook_id = stored(
        clean_ops, root, Source.WORLD_BANK, WORKBOOK_URL, workbook(), XLSX_MEDIA_TYPE
    )
    text_id = stored(clean_ops, root, Source.UPSTOX, "file.json", SECRET, "application/json")

    listed = client.get("/api/raw-artifacts").json()["artifacts"]

    assert [(a["id"], a["exact_bytes"]) for a in listed] == [(text_id, False), (workbook_id, True)]
    assert client.get(f"/api/raw-artifacts/{workbook_id}").json()["exact_bytes"] is True


def test_calendar_lists_the_holidays_and_special_sessions_of_the_years_it_shows(
    client: TestClient, clean_ops: Engine
) -> None:
    with Session(clean_ops) as session:
        holiday = Holiday(date(2026, 11, 13), "test holiday")
        import_holiday_list(session, 2026, [holiday], Source.UPSTOX, NOW)
        session.commit()
    muhurat = {"kind": "special_session", "description": "test muhurat"}
    client.put(
        "/api/calendar/days/2027-11-07", json={**muhurat, "opens": "18:00", "closes": "19:00"}
    )
    client.put("/api/calendar/days/2025-12-25", json={"kind": "holiday", "description": "old"})

    listed = client.get("/api/calendar").json()["days"]

    assert [(d["day"], d["kind"], d["source"]) for d in listed] == [
        ("2026-11-13", "holiday", "upstox"),
        ("2027-11-07", "special_session", "manual"),
    ]
    assert listed[1]["opens_at"] == "2027-11-07T18:00:00+05:30"
    assert listed[1]["closes_at"] == "2027-11-07T19:00:00+05:30"


def audited(engine: Engine, *entries: AuditLog) -> list[int]:
    with Session(engine) as session:
        session.add_all(entries)
        session.commit()
        return [entry.id for entry in entries]


def change(
    entity_type: str, after: dict[str, object], before: dict[str, object] | None = None
) -> AuditLog:
    return AuditLog(
        occurred_at=NOW,
        actor="user",
        action="set_thing",
        entity_type=entity_type,
        entity_id="1",
        before=before,
        after=after,
    )


def test_the_audit_log_pages_newest_first_and_filters_by_entity_type(
    client: TestClient, clean_ops: Engine
) -> None:
    ids = audited(
        clean_ops,
        change("theme", {"title": "a"}),
        change("sector", {"series": "b"}),
        change("theme", {"title": "c"}, before={"title": "a"}),
        change("theme", {"title": "d"}),
    )

    first = client.get("/api/audit-log", params={"limit": 2}).json()
    rest = client.get("/api/audit-log", params={"limit": 2, "before": first["next_before"]}).json()
    themes = client.get("/api/audit-log", params={"entity_type": "theme"}).json()

    assert [e["id"] for e in first["entries"]] == [ids[3], ids[2]]
    assert [e["id"] for e in rest["entries"]] == [ids[1], ids[0]]
    assert rest["next_before"] is None
    assert [e["id"] for e in themes["entries"]] == [ids[3], ids[2], ids[0]]
    assert first["entity_types"] == ["sector", "theme"]
    assert themes["entries"][1] == {
        "id": ids[2],
        "occurred_at": "2026-11-16T10:02:00+05:30",
        "actor": "user",
        "action": "set_thing",
        "entity_type": "theme",
        "entity_id": "1",
        "before": {"title": "a"},
        "after": {"title": "c"},
    }
    assert client.get("/api/audit-log", params={"limit": 201}).status_code == 422


def test_the_audit_log_redacts_secret_shapes_in_before_and_after(
    client: TestClient, clean_ops: Engine
) -> None:
    after: dict[str, object] = {
        "note": "sent Authorization: Bearer abc.def",
        "nested": [{"api_key": "fake-key"}],
    }
    audited(clean_ops, change("user_settings", after, before={"weights": {"tailwind": "1.5"}}))

    [found] = client.get("/api/audit-log").json()["entries"]

    assert found["after"] == {
        "note": "sent Authorization: [REDACTED]",
        "nested": [{"api_key": "[REDACTED]"}],
    }
    assert found["before"] == {"weights": {"tailwind": "1.5"}}


def test_openapi_lists_the_audit_route(client: TestClient) -> None:
    route = client.get("/openapi.json").json()["paths"]["/api/audit-log"]["get"]

    assert {p["name"] for p in route["parameters"]} == {"entity_type", "limit", "before"}
