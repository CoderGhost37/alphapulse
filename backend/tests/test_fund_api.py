"""Scheme search, NAVs traced to their file, the AMFI fetch log and raw files, over HTTP."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_amfi_nav import FIXTURE, MONDAY_MORNING, FakeAmfi, Harness, edited

from alphapulse.api import create_app
from alphapulse.models import AmfiHistoryWindow
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    harness = Harness(clean_ops, tmp_path, FakeAmfi())
    assert harness.run().error is None
    return harness


@pytest.fixture
def client(harness: Harness, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY_MORNING)
    with api_client(app) as client:
        yield client


def codes(response: list[dict[str, int]]) -> list[int]:
    return [scheme["amfi_code"] for scheme in response]


def test_schemes_are_found_by_name_words_code_or_isin(client: TestClient) -> None:
    by_name = client.get("/api/schemes", params={"q": "bandhan liquid"}).json()
    assert len(by_name) == 12
    assert all(s["name"] == "BANDHAN LIQUID Fund" for s in by_name)
    assert codes(client.get("/api/schemes", params={"q": "135762"}).json()) == [135762]
    shared_isin = client.get("/api/schemes", params={"q": "inf204kb1xn0"}).json()
    assert sorted(codes(shared_isin)) == [142916, 143451]
    assert client.get("/api/schemes", params={"q": "100%"}).json() == []
    assert client.get("/api/schemes", params={"q": "x"}).status_code == 422


def test_a_scheme_shows_its_latest_nav_as_of_date_and_source_file(client: TestClient) -> None:
    scheme = client.get("/api/schemes/135762").json()

    assert scheme["name"] == "Axis Children's Fund"
    assert (scheme["amc"], scheme["plan"], scheme["option"]) == (
        "Axis Mutual Fund",
        "direct",
        "Growth Option",
    )
    latest = scheme["latest_nav"]
    assert (latest["nav"], latest["nav_date"], latest["source"]) == (
        "31.0814",
        "2026-11-13",
        "amfi",
    )
    assert latest["artifact"]["name"] == "https://portal.amfiindia.com/spages/NAVAll.txt"
    assert latest["artifact"]["fetched_at"] == "2026-11-16T10:30:00+05:30"
    assert client.get("/api/schemes/148304").json()["latest_nav"] is None
    assert client.get("/api/schemes/999999").status_code == 404


def test_a_nav_series_points_each_nav_at_the_file_it_came_from(
    harness: Harness, client: TestClient
) -> None:
    harness.amfi.publish(edited(";31.0814;13-Nov-2026", ";31.2000;16-Nov-2026"))
    harness.run()

    series = client.get("/api/schemes/135762/navs").json()

    first, second = series["artifacts"]
    assert series["points"] == [
        {"nav_date": "2026-11-13", "nav": "31.0814", "artifact_id": first["id"]},
        {"nav_date": "2026-11-16", "nav": "31.2", "artifact_id": second["id"]},
    ]
    assert series["scheme"]["latest_nav"]["nav_date"] == "2026-11-16"
    later = client.get("/api/schemes/135762/navs", params={"from": "2026-11-14"}).json()
    assert [p["nav_date"] for p in later["points"]] == ["2026-11-16"]


def test_the_fetch_log_shows_each_fetch_with_its_checks(
    harness: Harness, client: TestClient
) -> None:
    harness.run()

    page = client.get("/api/amfi/fetches").json()

    unchanged, first = page["fetches"]
    assert (first["http_status"], unchanged["http_status"]) == (200, 304)
    assert first["problems"] == {"invalid_isin": 5, "zero_nav": 21}
    assert first["last_modified"] == "2026-11-16T14:54:31+05:30"
    assert [c["name"] for c in first["checks"]] == [
        "row_count",
        "nav_moves",
        "freshness",
        "dormant",
    ]
    assert {c["name"]: c["outcome"] for c in first["checks"]}["freshness"] == "passed"
    assert first["business_date"] == "2026-11-16"
    assert page["next_before"] is None


def test_the_raw_data_viewer_lists_and_shows_files_with_secrets_redacted(
    harness: Harness, client: TestClient, tmp_path: Path
) -> None:
    with Session(harness.engine) as session:
        RawStore(tmp_path).put(
            session,
            source=Source.UPSTOX,
            name="GET /v3/quotes",
            content=b"Authorization: Bearer abc.def\nltp=101.5\n",
            content_type="text/plain",
            fetched_at=datetime(2026, 11, 16, 5, 0, tzinfo=UTC),
        )
        session.commit()

    listing = client.get("/api/raw-artifacts").json()["artifacts"]
    upstox, navall = listing
    assert (navall["source"], navall["size_bytes"]) == ("amfi", len(FIXTURE))

    content = client.get(f"/api/raw-artifacts/{navall['id']}/content")
    assert content.headers["content-type"].startswith("text/plain")
    assert content.headers["x-raw-sha256"] == navall["sha256"]
    assert content.text == FIXTURE.decode()
    secret = client.get(f"/api/raw-artifacts/{upstox['id']}/content").text
    assert secret == "Authorization: [REDACTED]\nltp=101.5\n"
    filtered = client.get("/api/raw-artifacts", params={"source": "amfi"}).json()
    assert [a["id"] for a in filtered["artifacts"]] == [navall["id"]]
    assert client.get("/api/raw-artifacts/9999/content").status_code == 404


def test_history_windows_are_listed(harness: Harness, client: TestClient) -> None:
    with Session(harness.engine) as session:
        session.add(
            AmfiHistoryWindow(amc_id=3, from_date=date(2026, 8, 1), to_date=date(2026, 10, 29))
        )
        session.commit()

    (window,) = client.get("/api/amfi/history-windows").json()

    assert (window["amc_id"], window["status"], window["scheme_codes"]) == (3, "pending", [])


def test_navs_are_strings_in_the_openapi_schema(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()

    assert "/api/schemes/{amfi_code}/navs" in spec["paths"]
    assert "/api/raw-artifacts/{artifact_id}/content" in spec["paths"]
    assert spec["components"]["schemas"]["NavPoint"]["properties"]["nav"]["type"] == "string"
