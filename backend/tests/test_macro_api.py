"""Macro series and their observations over HTTP, including values as known at a past moment."""

import hashlib
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from pink_workbook import Book, Text, workbook
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_macro_jobs import (
    CPI_INDEX,
    CPI_ROWS,
    MONDAY,
    RECENT_WPI_ROWS,
    WORLD_BANK,
    WPI,
    WPI_INDEX,
    Harness,
    cpi_page,
    gva_pages,
    revised,
    revised_gva,
    wpi_page,
)

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.macro.jobs import (
    ingest_imf,
    ingest_mospi_cpi,
    ingest_mospi_gva,
    ingest_mospi_wpi,
    ingest_pink_sheet,
    ingest_world_bank,
)
from alphapulse.models import JobRun
from alphapulse.settings import Settings

INDIA_GDP = "NY.GDP.MKTP.KD.ZG:IND"


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    harness = Harness(clean_ops, tmp_path)
    assert harness.run("macro_world_bank", ingest_world_bank).error is None
    harness.sources.world_bank = WORLD_BANK.replace(b"7.56666179284244", b"7.6")
    assert harness.run("macro_world_bank", ingest_world_bank).error is None
    assert harness.run("macro_imf", ingest_imf).error is None
    return harness


@pytest.fixture
def client(harness: Harness, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY + timedelta(days=1))
    with api_client(app) as client:
        yield client


def series_id(client: TestClient, code: str) -> int:
    (found,) = [item for item in client.get("/api/macro/series").json() if item["code"] == code]
    return int(found["id"])


def test_series_list_each_series_with_its_latest_value_as_a_string(client: TestClient) -> None:
    listed = client.get("/api/macro/series").json()

    india = next(item for item in listed if item["code"] == INDIA_GDP)
    assert india["source"] == "world_bank"
    assert (india["frequency"], india["year_start_month"]) == ("annual", 1)
    assert (india["name"], india["unit"], india["geography"]) == (
        "Real GDP growth",
        "% a year",
        "IND",
    )
    assert india["periods"] == 65
    assert india["latest"]["period_start"] == "2025-01-01"
    assert india["latest"]["value"] == "7.6"
    assert india["latest"]["known_from"].endswith("+05:30")


def test_series_filter_by_source_geography_and_name(client: TestClient) -> None:
    imf = client.get("/api/macro/series", params={"source": "imf", "geography": "ind"}).json()
    assert {item["code"] for item in imf} == {"NGDP_RPCH:IND", "PCPIPCH:IND", "BCA_NGDPD:IND"}

    named = client.get("/api/macro/series", params={"q": "export volume"}).json()
    assert {item["geography"] for item in named} == {"IND", "USA", "CHN", "WLD"}


def test_observations_show_the_current_value_and_how_often_it_was_revised(
    client: TestClient,
) -> None:
    body = client.get(f"/api/macro/series/{series_id(client, INDIA_GDP)}/observations").json()

    points: list[dict[str, Any]] = body["points"]
    assert len(points) == 65
    assert points == sorted(points, key=lambda point: point["period_start"])
    latest = points[-1]
    assert (latest["period_start"], latest["value"], latest["revisions"]) == (
        "2025-01-01",
        "7.6",
        1,
    )
    assert points[0]["revisions"] == 0
    artifact_ids = {artifact["id"] for artifact in body["artifacts"]}
    assert {point["artifact_id"] for point in points} <= artifact_ids


def test_as_of_reads_values_as_they_were_known_then(client: TestClient) -> None:
    url = f"/api/macro/series/{series_id(client, INDIA_GDP)}/observations"
    # The first run started at MONDAY; the revision came an hour or more later.
    first_run = (MONDAY + timedelta(minutes=30)).isoformat()

    body = client.get(url, params={"as_of": first_run, "from": "2025-01-01"}).json()

    (point,) = body["points"]
    assert (point["value"], point["revisions"]) == ("7.56666179284244", 0)
    assert body["as_of"].startswith("2026-11-16T06:45")


def test_a_revised_cpi_month_reads_as_known_before_and_after_the_revision(
    clean_ops: Engine, tmp_path: Path
) -> None:
    harness = Harness(clean_ops, tmp_path)
    harness.sources.cpi = {(None, 1): cpi_page(CPI_ROWS)}
    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    revised = [row | {"index": "110.20"} if row is CPI_ROWS[0] else row for row in CPI_ROWS]
    harness.sources.cpi = {("2025,2026", 1): cpi_page(revised)}
    harness.run("macro_mospi_cpi", ingest_mospi_cpi)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY + timedelta(days=1))

    with api_client(app) as client:
        url = f"/api/macro/series/{series_id(client, CPI_INDEX)}/observations"
        october = {"from": "2026-10-01"}
        before = client.get(url, params={**october, "as_of": MONDAY.isoformat()}).json()
        now = client.get(url, params=october).json()

    assert [(p["value"], p["revisions"]) for p in before["points"]] == [("110.05", 0)]
    assert [(p["value"], p["revisions"]) for p in now["points"]] == [("110.2", 1)]
    (artifact,) = now["artifacts"]
    assert "getCPIData" in artifact["name"]
    assert artifact["id"] == now["points"][0]["artifact_id"] != before["points"][0]["artifact_id"]


def test_wpi_is_listed_with_its_base_and_a_revision_reads_as_known_at_each_moment(
    clean_ops: Engine, tmp_path: Path
) -> None:
    harness = Harness(clean_ops, tmp_path)
    harness.sources.wpi = {(None, 1): WPI}
    harness.run("macro_mospi_wpi", ingest_mospi_wpi)
    final = revised(RECENT_WPI_ROWS, "August", 2026, "111.2")
    harness.sources.wpi = {("2025,2026", 1): wpi_page(final)}
    harness.run("macro_mospi_wpi", ingest_mospi_wpi)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY + timedelta(days=1))

    with api_client(app) as client:
        (listed,) = client.get("/api/macro/series", params={"source": "mospi"}).json()
        url = f"/api/macro/series/{series_id(client, WPI_INDEX)}/observations"
        august = {"from": "2026-08-01", "to": "2026-08-01"}
        before = client.get(url, params={**august, "as_of": MONDAY.isoformat()}).json()
        now = client.get(url, params=august).json()

    assert (listed["code"], listed["name"], listed["unit"], listed["periods"]) == (
        WPI_INDEX,
        "WPI, all commodities, 2022-23 base",
        "index, 2022-23 = 100",
        43,
    )
    assert (listed["latest"]["period_start"], listed["latest"]["value"]) == ("2026-10-01", "113.3")
    assert [(p["value"], p["revisions"]) for p in before["points"]] == [("110.8", 0)]
    assert [(p["value"], p["revisions"]) for p in now["points"]] == [("111.2", 1)]
    (artifact,) = now["artifacts"]
    assert "getWpiRecords" in artifact["name"]
    assert artifact["id"] == now["points"][0]["artifact_id"] != before["points"][0]["artifact_id"]


def test_gva_is_listed_by_financial_quarter_and_a_revised_quarter_reads_as_known_at_each_moment(
    clean_ops: Engine, tmp_path: Path
) -> None:
    harness = Harness(clean_ops, tmp_path)
    harness.sources.gva = gva_pages()
    harness.run("macro_mospi_gva", ingest_mospi_gva)
    harness.sources.gva[(15, 1)] = revised_gva(15, "2022-23", "Q1", "5549900")
    harness.run("macro_mospi_gva", ingest_mospi_gva)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY + timedelta(days=1))

    with api_client(app) as client:
        listed = client.get("/api/macro/series", params={"source": "mospi"}).json()
        total_id = series_id(client, "nas:2022-23:gva:quarterly:15:constant")
        url = f"/api/macro/series/{total_id}/observations"
        oldest = {"from": "2022-04-01", "to": "2022-04-01"}
        before = client.get(url, params={**oldest, "as_of": MONDAY.isoformat()}).json()
        now = client.get(url, params=oldest).json()
        everything = client.get(url).json()
        raw = client.get(f"/api/raw-artifacts/{now['points'][0]['artifact_id']}/content")

    assert len(listed) == 9
    total = next(item for item in listed if item["id"] == total_id)
    assert (total["name"], total["unit"], total["frequency"], total["year_start_month"]) == (
        "Real GVA, Total Gross Value Added",
        "₹ crore at 2022-23 prices",
        "quarterly",
        4,
    )
    assert total["periods"] == 17
    assert (total["latest"]["period_start"], total["latest"]["value"]) == ("2026-04-01", "7382453")
    assert [(p["value"], p["revisions"]) for p in before["points"]] == [("5549823", 0)]
    assert [(p["value"], p["revisions"]) for p in now["points"]] == [("5549900", 1)]
    (artifact,) = now["artifacts"]
    assert "getNASData" in artifact["name"] and "industry_code=15&" in artifact["name"]
    assert artifact["id"] == now["points"][0]["artifact_id"] != before["points"][0]["artifact_id"]
    assert b'"constant_price": "5549900"' in raw.content
    q4 = next(p for p in everything["points"] if p["period_start"] == "2026-01-01")
    assert q4["value"] == "8115125"


def test_before_the_first_fetch_a_series_has_no_points(client: TestClient) -> None:
    url = f"/api/macro/series/{series_id(client, INDIA_GDP)}/observations"

    body = client.get(url, params={"as_of": (MONDAY - timedelta(days=1)).isoformat()}).json()

    assert (body["points"], body["artifacts"]) == ([], [])


def test_as_of_without_a_time_zone_is_rejected(client: TestClient) -> None:
    url = f"/api/macro/series/{series_id(client, INDIA_GDP)}/observations"

    response = client.get(url, params={"as_of": "2026-11-16T10:00:00"})

    assert response.status_code == 422


def test_an_unknown_series_is_404(client: TestClient) -> None:
    assert client.get("/api/macro/series/999999/observations").status_code == 404


def test_macro_values_are_strings_in_the_openapi_schema(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    assert schemas["ObservationOut"]["properties"]["value"]["type"] == "string"
    assert schemas["LatestPoint"]["properties"]["value"]["type"] == "string"


def test_a_series_whose_source_states_no_publication_has_no_edition(client: TestClient) -> None:
    body = client.get(f"/api/macro/series/{series_id(client, INDIA_GDP)}/observations").json()

    assert body["edition"] is None


def pink_sheet(updated: str, definition: str, january: str) -> bytes:
    """A workbook with its own date, Dubai definition and Dubai price for Jan 2000."""
    descriptions = [
        (definition, provider) if text.startswith("Crude oil, Dubai") else (text, provider)
        for text, provider in Book().descriptions
    ]
    book = Book(updated=Text(updated), descriptions=descriptions)
    return workbook(book.with_cell("Crude oil, Dubai", "2000M01", january))


def test_a_pink_sheet_series_reads_the_file_captured_by_each_moment(
    clean_ops: Engine, tmp_path: Path
) -> None:
    harness = Harness(clean_ops, tmp_path)
    first = pink_sheet("Updated on November 03, 2026", "Crude oil, Dubai as file A says", "102")
    second = pink_sheet("Updated on November 10, 2026", "Crude oil, Dubai as file B says", "102.5")
    starts: list[datetime] = []
    for content in (first, second, first):
        harness.sources.pink_sheet.publish(content)
        result = harness.run("macro_pink_sheet", ingest_pink_sheet)
        assert result.error is None
        with Session(clean_ops) as session:
            started_at = session.get_one(JobRun, result.run_id).started_at
        assert started_at is not None
        starts.append(started_at)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: MONDAY + timedelta(days=1))

    with api_client(app) as client:
        url = f"/api/macro/series/{series_id(client, 'pink:crude_oil_dubai')}/observations"

        def known(moment: datetime | None) -> dict[str, Any]:
            january = {"from": "2000-01-01", "to": "2000-01-01"}
            when = {"as_of": moment.isoformat()} if moment else {}
            body: dict[str, Any] = client.get(url, params=january | when).json()
            return body

        before = known(starts[0] - timedelta(seconds=1))
        after_a = known(starts[1] - timedelta(seconds=1))
        after_b = known(starts[2] - timedelta(seconds=1))
        now = known(None)
        raw = client.get(f"/api/raw-artifacts/{now['edition']['artifact']['id']}/content")

    def seen(body: dict[str, Any]) -> tuple[object, ...]:
        (point,) = body["points"]
        edition = body["edition"]
        return (
            point["value"],
            point["revisions"],
            point["artifact_id"],
            edition["artifact"]["id"],
            edition["published_on"],
            edition["known_from"],
            edition["definition"],
        )

    def ist(moment: datetime) -> str:
        return moment.astimezone(IST).isoformat()

    assert (before["points"], before["edition"]) == ([], None)
    file_a, file_b = after_a["edition"]["artifact"]["id"], after_b["edition"]["artifact"]["id"]
    assert file_a != file_b
    assert seen(after_a) == (
        "102",
        0,
        file_a,
        file_a,
        "2026-11-03",
        ist(starts[0]),
        "Crude oil, Dubai as file A says",
    )
    assert seen(after_b) == (
        "102.5",
        1,
        file_b,
        file_b,
        "2026-11-10",
        ist(starts[1]),
        "Crude oil, Dubai as file B says",
    )
    assert seen(now) == (
        "102",
        2,
        file_a,
        file_a,
        "2026-11-03",
        ist(starts[2]),
        "Crude oil, Dubai as file A says",
    )
    # File A's bytes were first fetched in the first run, before this third capture.
    assert now["edition"]["artifact"]["fetched_at"] == ist(starts[0])
    assert now["edition"]["artifact"]["sha256"] == hashlib.sha256(first).hexdigest()
    assert now["edition"]["attribution"].splitlines()[0] == (
        "The World Bank: Commodity Prices - History and Projections: Test provider for "
        "crude_oil_dubai."
    )
    assert raw.content == first
