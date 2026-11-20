"""AMFI market-cap lists over HTTP and the CLI: uploads, members' categories, lookups at a
moment, the stored file, and what is refused.
"""

import hashlib
import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from amfi_workbook import CANARY, DEC_2025, JUN_2026, REAL_ROWS, Raw, book, parts, workbook
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_universe_import import FILE, run

from alphapulse.api import create_app
from alphapulse.models import CapListCapture, RawArtifact
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.settings import Settings
from alphapulse.universe_api import MAX_CAP_FILE_BYTES

NOW = datetime(2026, 11, 18, 4, 0, tzinfo=UTC)
STEP = timedelta(minutes=1)
XLSX = {"content-type": XLSX_MEDIA_TYPE}
JUN_BOOK = book(JUN_2026)
JUN = workbook(JUN_BOOK)
DEC = workbook(book(DEC_2025))
SHORT = JUN_BOOK.first(260)
HDFC_BANK, TD_POWER, BHARTI = "INE040A01034", "INE419M01035", "INE397D01024"
JUN_MEMBERS = {"members": 500, "large": 5, "mid": 6, "small": 3, "not_in_list": 486}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=STEP)


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        run(session, RawStore(tmp_path), FILE, date(2026, 11, 17))
        session.commit()
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def upload(
    client: TestClient, content: bytes, name: str = "a.xlsx", **headers: str
) -> tuple[int, dict[str, Any]]:
    response = client.post(
        "/api/universe/cap-lists",
        params={"file_name": name},
        content=content,
        headers=XLSX | headers,
    )
    return response.status_code, response.json()


def member(client: TestClient, isin: str) -> dict[str, Any]:
    members = client.get("/api/universe").json()["members"]
    found: dict[str, Any] = next(m for m in members if m["isin"] == isin)
    return found


def lookup(client: TestClient, *isins: str, **params: str) -> tuple[int, dict[str, Any]]:
    response = client.get("/api/universe/caps", params={"isin": list(isins), **params})
    return response.status_code, response.json()


def stored(engine: Engine) -> tuple[int, int]:
    """Captures and raw artifacts recorded, to show a refused upload left nothing behind."""
    with Session(engine) as session:
        return (
            session.scalar(select(func.count()).select_from(CapListCapture)) or 0,
            session.scalar(select(func.count()).select_from(RawArtifact)) or 0,
        )


def test_an_uploaded_list_gives_each_member_its_category(
    client: TestClient, clock: FakeClock
) -> None:
    before = member(client, HDFC_BANK)
    reading = clock.now

    status, body = upload(client, JUN, "AverageMarketCapitalization30Jun2026.xlsx")

    assert status == 201
    assert body["outcome"] == "in_use"
    assert body["members"] == JUN_MEMBERS
    assert body["uploaded"] == body["in_use"]
    in_use = body["in_use"]
    assert (in_use["period_end"], in_use["entries"], in_use["in_use"]) == ("2026-06-30", 5427, True)
    assert datetime.fromisoformat(in_use["captured_at"]) == reading
    assert in_use["captured_at"].endswith("+05:30")
    assert in_use["file"]["name"] == "AverageMarketCapitalization30Jun2026.xlsx"
    assert in_use["file"]["sha256"] == hashlib.sha256(JUN).hexdigest()
    universe = client.get("/api/universe").json()
    assert universe["cap_list"] == in_use
    hdfc = member(client, HDFC_BANK)
    assert hdfc == before | {
        "cap": {
            "status": "listed",
            "category": "large",
            "rank": 2,
            "average_crore": "1286453.2326860451",
        }
    }
    assert member(client, TD_POWER)["cap"] == {"status": "not_in_list"}


def test_the_upload_reads_the_clock_once(client: TestClient, clock: FakeClock) -> None:
    reading = clock.now

    _, body = upload(client, JUN)

    assert clock.now == reading + STEP
    assert datetime.fromisoformat(body["in_use"]["captured_at"]) == reading


def test_every_real_average_leaves_the_api_as_its_exact_decimal(client: TestClient) -> None:
    upload(client, JUN)
    real = REAL_ROWS[JUN_2026]

    _, body = lookup(client, *(row.isin for row in real))

    for row, found in zip(real, body["caps"], strict=True):
        assert found["isin"] == row.isin
        assert found["company_name"] == row.name
        assert found["cap"]["rank"] == row.rank
        assert Decimal(found["cap"]["average_crore"]) == Decimal(row.average)
        assert found["cap"]["average_crore"] == format(Decimal(row.average), "f")


def test_a_38_digit_average_is_sent_exactly(client: TestClient) -> None:
    widest = "12345678901234.123456789012345678901234"
    upload(client, workbook(SHORT.with_cell("J5", Raw('s="2"', f"<v>{widest}</v>"))))

    _, body = lookup(client, BHARTI)

    assert body["caps"][0]["cap"]["average_crore"] == widest
    assert member(client, BHARTI)["cap"]["average_crore"] == widest


def test_a_repeat_under_another_name_is_200_and_writes_nothing(
    client: TestClient, clean_ops: Engine
) -> None:
    _, first = upload(client, JUN, "a.xlsx")
    before = stored(clean_ops)

    status, body = upload(client, JUN, "copy of a.xlsx")

    assert status == 200
    assert body["outcome"] == "unchanged"
    assert body["uploaded"] == first["uploaded"]
    assert stored(clean_ops) == before


def test_an_older_period_is_kept_as_history(client: TestClient) -> None:
    upload(client, JUN, "jun.xlsx")

    status, body = upload(client, DEC, "dec.xlsx")

    assert status == 201
    assert body["outcome"] == "history"
    assert (body["uploaded"]["period_end"], body["uploaded"]["in_use"]) == ("2025-12-31", False)
    assert body["in_use"]["period_end"] == "2026-06-30"
    assert client.get("/api/universe").json()["cap_list"]["period_end"] == "2026-06-30"
    assert body["members"] == JUN_MEMBERS


def test_captures_are_listed_newest_first_up_to_a_limit(client: TestClient) -> None:
    upload(client, JUN, "jun.xlsx")
    upload(client, DEC, "dec.xlsx")

    listed = client.get("/api/universe/cap-lists").json()
    one = client.get("/api/universe/cap-lists", params={"limit": 1}).json()

    assert [(c["file"]["name"], c["in_use"]) for c in listed] == [
        ("dec.xlsx", False),
        ("jun.xlsx", True),
    ]
    assert one == listed[:1]
    for limit in (0, 201):
        response = client.get("/api/universe/cap-lists", params={"limit": limit})
        assert response.status_code == 422


def test_a_lookup_reads_the_list_in_use_at_a_moment(client: TestClient) -> None:
    _, december = upload(client, DEC, "dec.xlsx")
    _, june = upload(client, JUN, "jun.xlsx")
    dec_at = datetime.fromisoformat(december["in_use"]["captured_at"])
    jun_at = datetime.fromisoformat(june["in_use"]["captured_at"])

    def at(moment: datetime) -> dict[str, Any]:
        status, body = lookup(client, HDFC_BANK, TD_POWER, as_of=moment.isoformat())
        assert status == 200
        return body

    before, between, after = at(dec_at - STEP), at(dec_at), at(jun_at)
    assert before["cap_list"] is None
    assert [c["cap"] for c in before["caps"]] == [{"status": "not_loaded"}] * 2
    assert between["cap_list"]["period_end"] == "2025-12-31"
    assert between["cap_list"]["in_use"] is False
    assert [c["cap"]["status"] for c in between["caps"]] == ["not_in_list", "not_in_list"]
    assert after["cap_list"]["period_end"] == "2026-06-30"
    assert after["caps"][0]["cap"]["average_crore"] == "1286453.2326860451"
    assert after["caps"][1] == {
        "isin": TD_POWER,
        "company_name": None,
        "cap": {"status": "not_in_list"},
    }


@pytest.mark.parametrize(
    ("params", "reason"),
    [
        ({"isin": [HDFC_BANK], "as_of": "2026-11-18T09:30:00"}, "as_of needs a time zone"),
        ({"isin": ["INE040A0103"]}, "not an ISIN: 'INE040A0103'"),
        ({}, "Field required"),
        ({"isin": [HDFC_BANK] * 501}, "List should have at most 500 items"),
    ],
    ids=["zoneless-as-of", "bad-isin", "no-isin", "too-many"],
)
def test_a_lookup_outside_its_bounds_is_refused(
    client: TestClient, params: dict[str, Any], reason: str
) -> None:
    response = client.get("/api/universe/caps", params=params)

    assert response.status_code == 422
    assert reason in str(response.json()["detail"])


def test_a_lookup_takes_isins_in_any_case_once(client: TestClient) -> None:
    upload(client, JUN)

    _, body = lookup(client, HDFC_BANK.lower(), HDFC_BANK)

    assert [c["isin"] for c in body["caps"]] == [HDFC_BANK]


def test_the_file_downloads_as_uploaded(client: TestClient) -> None:
    _, body = upload(client, JUN, "AverageMarketCapitalization30Jun2026.xlsx")

    response = client.get(f"/api/raw-artifacts/{body['in_use']['file']['id']}/content")

    assert response.content == JUN
    assert response.headers["x-raw-sha256"] == hashlib.sha256(JUN).hexdigest()
    assert response.headers["content-disposition"] == (
        'attachment; filename="AverageMarketCapitalization30Jun2026.xlsx"'
    )


@pytest.mark.parametrize(
    ("content", "headers", "status", "reason"),
    [
        (JUN, {"content-type": "text/csv"}, 415, f"send the file as {XLSX_MEDIA_TYPE}"),
        (JUN, {"content-type": ""}, 415, "send the file as"),
        (b"Sr. No.,Company name\n", {}, 422, "the file is not an XLSX workbook"),
        (
            workbook(replace(SHORT, title="Average Market Capitalization")),
            {},
            422,
            "FINAL A1 says 'Average Market Capitalization', not",
        ),
        (workbook(SHORT.first(250)), {}, 422, "FINAL ranks 250 companies"),
        (
            workbook(SHORT.with_cell("J5", Raw('t="e"', "<f>AVERAGE(E5)</f><v>#N/A</v>"))),
            {},
            422,
            "FINAL J5 holds a formula with the error '#N/A'",
        ),
        (
            workbook(replace(SHORT, title=SHORT.title.replace("2026", "2027"))),
            {},
            422,
            "ending 30 Jun 2027, after today (18 Nov 2026 in IST)",
        ),
    ],
    ids=["csv", "no-type", "not-a-zip", "title", "too-short", "error-cache", "future-period"],
)
def test_a_refused_upload_changes_nothing(
    client: TestClient,
    clean_ops: Engine,
    content: bytes,
    headers: dict[str, str],
    status: int,
    reason: str,
) -> None:
    before = stored(clean_ops)

    code, body = upload(client, content, **headers)

    assert code == status
    assert reason in body["detail"]
    assert CANARY not in body["detail"]
    assert stored(clean_ops) == before
    assert client.get("/api/universe").json()["cap_list"] is None


def test_an_upload_over_the_size_limit_is_refused_before_it_is_read(
    client: TestClient, clean_ops: Engine
) -> None:
    too_big = JUN + b"\0" * (MAX_CAP_FILE_BYTES - len(JUN) + 1)

    declared, _ = upload(client, too_big)
    streamed = client.post(
        "/api/universe/cap-lists",
        params={"file_name": "big.xlsx"},
        content=iter([too_big[:MAX_CAP_FILE_BYTES], too_big[MAX_CAP_FILE_BYTES:]]),
        headers=XLSX,
    )

    assert declared == 413
    assert "content-length" not in streamed.request.headers
    assert streamed.status_code == 413
    assert stored(clean_ops) == (0, 1)


def test_sector_confirmations_and_moves_keep_their_shape(client: TestClient) -> None:
    upload(client, JUN)
    path = f"/api/universe/instruments/{HDFC_BANK}/sector"

    confirmed = client.post(f"{path}/confirm", json={"sector_code": "banks"}).json()
    moved = client.put(path, json={"sector_code": "nbfc"}).json()

    assert "cap" not in confirmed
    assert (moved["sector_code"], moved["basis"]) == ("nbfc", "manual")
    assert member(client, HDFC_BANK)["cap"]["category"] == "large"


def test_document_properties_never_reach_json_or_logs(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    _, body = upload(client, JUN)
    texts = [
        str(body),
        client.get("/api/universe").text,
        client.get("/api/universe/cap-lists").text,
        client.get("/api/universe/caps", params={"isin": HDFC_BANK}).text,
        client.get(f"/api/raw-artifacts/{body['in_use']['file']['id']}").text,
    ]

    assert CANARY.encode() in parts(SHORT)["docProps/core.xml"]
    assert all(CANARY not in text for text in texts)
    assert CANARY not in caplog.text


def test_the_cli_loads_a_list_and_says_what_changed(
    clean_ops: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from alphapulse.processes import main

    monkeypatch.setenv("RAW_DATA_DIR", str(tmp_path / "raw"))
    with Session(clean_ops) as session:
        run(session, RawStore(tmp_path / "raw"), FILE, date(2026, 11, 17))
        session.commit()
    june, december = tmp_path / "jun.xlsx", tmp_path / "dec.xlsx"
    june.write_bytes(JUN)
    december.write_bytes(DEC)

    outputs = []
    for path in (june, december, june):
        with pytest.raises(SystemExit) as exit_info:
            main(["universe", "caps", str(path)])
        assert exit_info.value.code == 0
        outputs.append(capsys.readouterr().out.splitlines())

    assert outputs == [
        [
            "AMFI list for the six months ended 30 Jun 2026: 5427 companies. Now in use.",
            "NIFTY 500 members: 5 large, 6 mid, 3 small, 486 not in the list.",
        ],
        [
            "AMFI list for the six months ended 31 Dec 2025: 5372 companies. Kept as history. "
            "The list in use is still the one for the six months ended 30 Jun 2026.",
            "NIFTY 500 members: 5 large, 6 mid, 3 small, 486 not in the list.",
        ],
        [
            "This file is already the latest list for the six months ended 30 Jun 2026. "
            "Nothing changed.",
            "NIFTY 500 members: 5 large, 6 mid, 3 small, 486 not in the list.",
        ],
    ]
    with Session(clean_ops) as session:
        assert session.scalar(select(func.count()).select_from(CapListCapture)) == 2


def test_the_cli_refuses_a_file_and_exits_non_zero(
    clean_ops: Engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from alphapulse.processes import main

    monkeypatch.setenv("RAW_DATA_DIR", str(tmp_path / "raw"))
    path = tmp_path / "list.xlsx"
    path.write_bytes(workbook(SHORT.first(250)))

    with pytest.raises(SystemExit) as exit_info:
        main(["universe", "caps", str(path)])

    assert exit_info.value.code == 2
    assert "FINAL ranks 250 companies" in capsys.readouterr().err
    assert stored(clean_ops) == (0, 0)
