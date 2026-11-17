"""Macro series and their observations over HTTP, including values as known at a past moment."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from test_macro_jobs import MONDAY, WORLD_BANK, Harness

from alphapulse.api import create_app
from alphapulse.macro.jobs import ingest_imf, ingest_world_bank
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
    with TestClient(app) as client:
        yield client


def series_id(client: TestClient, code: str) -> int:
    (found,) = [item for item in client.get("/api/macro/series").json() if item["code"] == code]
    return int(found["id"])


def test_series_list_each_series_with_its_latest_value_as_a_string(client: TestClient) -> None:
    listed = client.get("/api/macro/series").json()

    india = next(item for item in listed if item["code"] == INDIA_GDP)
    assert india["source"] == "world_bank"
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
