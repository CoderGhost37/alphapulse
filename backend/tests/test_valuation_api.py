"""The Nifty 50 P/E history over HTTP: uploading files and reading the latest day against its
own history, and the CLI that loads several files at once.
"""

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import host_limit
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.models import IndexValuation, ValuationUpload
from alphapulse.settings import Settings

NOW = datetime(2026, 11, 21, 10, 0, tzinfo=IST)
CLI = str(Path(sys.executable).parent / "alphapulse")


def export(rows: list[tuple[date, str, str, str]]) -> bytes:
    lines = ["Index Name,Date,P/E,P/B,Div Yield%"]
    lines += [f"NIFTY 50,{day:%d-%b-%Y},{pe},{pb},{dy}" for day, pe, pb, dy in rows]
    return ("\r\n".join(lines) + "\r\n").encode()


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: NOW)
    with api_client(app) as client:
        yield client


def upload(client: TestClient, content: bytes, name: str = "pe.csv") -> dict[str, Any]:
    response = client.post(
        "/api/market/valuation/uploads",
        params={"file_name": name},
        content=content,
        headers={"content-type": "text/csv"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def test_with_nothing_uploaded_each_figure_says_to_upload_the_history(client: TestClient) -> None:
    body = client.get("/api/market/valuation").json()
    assert (body["index_code"], body["day"], body["stored_days"], body["source"]) == (
        "NIFTY 50",
        None,
        0,
        "nse_indices",
    )
    assert [f["missing"] for f in body["figures"]] == [
        "Upload the Nifty 50 P/E history from niftyindices.com."
    ] * 3
    assert body["latest_upload"] is None and body["latest_file"] is None
    assert "Reports, then Historical Data" in body["how_to_download"][0]


def test_an_upload_reports_its_days_and_refused_lines_and_the_reading_follows(
    client: TestClient,
) -> None:
    rows = [
        (date(2026, 11, 17), "21", "3.40", "1.40"),
        (date(2026, 11, 18), "24", "3.60", "1.20"),
        (date(2026, 11, 19), "22", "3.50", "1.30"),
        (date(2026, 11, 20), "23", "3.55", "1.25"),
    ]
    content = export(rows) + b"NIFTY 50,21-Nov-2026,n/a,3.5,1.3\r\n"
    body = upload(client, content, "NIFTY 50_PE_2026.csv")
    assert (body["added"], body["revised"], body["unchanged"], body["rejected"]) == (4, 0, 0, 1)
    assert body["header"] == ["Index Name", "Date", "P/E", "P/B", "Div Yield%"]
    assert body["rejected_lines"] == [
        {"line": 6, "text": "NIFTY 50,21-Nov-2026,n/a,3.5,1.3", "reason": "has no P/E"}
    ]
    assert (body["first_day"], body["last_day"]) == ("2026-11-17", "2026-11-20")
    artifact = body["file"]
    assert isinstance(artifact, dict) and artifact["name"] == "NIFTY 50_PE_2026.csv"
    raw = client.get(f"/api/raw-artifacts/{artifact['id']}/content")
    assert raw.content == content

    reading = client.get("/api/market/valuation").json()
    assert (reading["day"], reading["first_day"], reading["stored_days"], reading["stale"]) == (
        "2026-11-20",
        "2026-11-17",
        4,
        None,
    )
    pe, pb, dy = reading["figures"]
    assert (pe["name"], pe["value"], pe["day"], pe["missing"]) == ("P/E", "23", "2026-11-20", None)
    every, ten, five = pe["windows"]
    # 23 among 21, 24, 22 and 23: two below, one equal, (2 + 0.5) / 4 * 100 = 62.5.
    assert (every["key"], every["days"], every["below"], every["equal"]) == ("all", 4, 2, 1)
    assert (every["percentile"], every["median"], every["middle"]) == ("62.5", "22.5", ["22", "23"])
    assert (every["low"], every["high"], every["start"]) == ("21", "24", "2026-11-17")
    assert ten["missing"] is not None and ten["percentile"] is None
    assert five["missing"] == (
        "The stored history starts on 17 Nov 2026, so it does not reach 5 years back to "
        "20 Nov 2021."
    )
    assert (pb["value"], pb["windows"][0]["percentile"]) == ("3.55", "62.5")
    assert (dy["name"], dy["unit"], dy["value"], dy["windows"][0]["percentile"]) == (
        "Dividend yield",
        "percent",
        "1.25",
        "37.5",
    )
    assert reading["latest_upload"]["id"] == body["id"]
    assert reading["latest_file"]["name"] == "NIFTY 50_PE_2026.csv"


def test_a_latest_day_over_7_days_old_is_stale(client: TestClient) -> None:
    upload(client, export([(date(2026, 11, 13), "22", "3.5", "1.3")]))
    reading = client.get("/api/market/valuation").json()
    assert reading["stale"] == (
        "The latest stored day is 13 Nov 2026, 8 days ago. Upload this year's file again for "
        "the days since."
    )
    upload(client, export([(date(2026, 11, 14), "22", "3.5", "1.3")]))
    assert client.get("/api/market/valuation").json()["stale"] is None


def test_the_latest_days_file_is_named_even_after_an_older_year_is_uploaded(
    client: TestClient,
) -> None:
    upload(client, export([(date(2026, 11, 20), "23", "3.5", "1.3")]), "2026.csv")
    older = upload(client, export([(date(2025, 11, 20), "21", "3.4", "1.4")]), "2025.csv")
    reading = client.get("/api/market/valuation").json()
    assert reading["latest_file"]["name"] == "2026.csv"
    assert reading["latest_upload"]["id"] == older["id"]


def test_uploading_the_same_file_twice_stores_each_day_once(
    client: TestClient, clean_ops: Engine
) -> None:
    content = export([(date(2026, 11, 20), "23", "3.5", "1.3")])
    upload(client, content)
    again = upload(client, content)
    assert (again["added"], again["unchanged"]) == (0, 1)
    with Session(clean_ops) as session:
        assert session.scalar(select(func.count()).select_from(IndexValuation)) == 1
    listed = client.get("/api/market/valuation/uploads").json()
    assert [item["id"] for item in listed] == [again["id"], again["id"] - 1]


@pytest.mark.parametrize(
    ("content", "content_type", "status"),
    [
        (b"Symbol,Close\nNIFTY,24000\n", "text/csv", 422),
        (b"Date,P/E\n20-Nov-2026,22\n", "application/json", 415),
        (b"x" * (1024 * 1024 + 1), "text/csv", 413),
    ],
)
def test_an_upload_that_cannot_be_read_is_refused(
    client: TestClient, clean_ops: Engine, content: bytes, content_type: str, status: int
) -> None:
    response = client.post(
        "/api/market/valuation/uploads",
        params={"file_name": "x.csv"},
        content=content,
        headers={"content-type": content_type},
    )
    assert response.status_code == status
    with Session(clean_ops) as session:
        assert session.scalars(select(ValuationUpload)).all() == []


def test_the_cli_loads_several_files_and_lists_refused_lines(
    clean_ops: Engine, tmp_path: Path
) -> None:
    today = datetime.now(IST).date()
    first = tmp_path / "2025.csv"
    second = tmp_path / "2026.csv"
    days = [today - timedelta(days=n) for n in (3, 2, 1)]
    first.write_bytes(export([(days[0], "21", "3.4", "1.4"), (days[1], "22", "3.5", "1.3")]))
    second.write_bytes(
        export([(days[1], "22", "3.5", "1.3"), (days[2], "23", "3.6", "1.2")])
        + b"NIFTY 50,not a day,1,1,1\r\n"
    )
    missing = tmp_path / "missing.csv"
    env = os.environ | {"RAW_DATA_DIR": str(tmp_path / "raw")}

    result = subprocess.run(
        [CLI, "market", "nifty-pe", "import", str(first), str(second), str(missing)],
        capture_output=True,
        text=True,
        timeout=host_limit(60),
        env=env,
    )

    assert result.returncode == 1, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == (
        f"{first}: NIFTY 50 {days[0]:%d %b %Y} to {days[1]:%d %b %Y}. Days added 2, revised 0, "
        "unchanged 0. Lines rejected 0."
    )
    assert lines[1] == (
        f"{second}: NIFTY 50 {days[1]:%d %b %Y} to {days[2]:%d %b %Y}. Days added 1, "
        "revised 0, unchanged 1. Lines rejected 1."
    )
    assert lines[2] == (
        "  line 4 date 'not a day' is not a date like 20-Nov-2026: NIFTY 50,not a day,1,1,1"
    )
    assert lines[3].startswith(f"{missing}: not loaded: ")
    with Session(clean_ops) as session:
        assert session.scalar(select(func.count()).select_from(IndexValuation)) == 3
