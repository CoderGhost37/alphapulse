"""The research universe over HTTP: members by sector, imports and sector choices."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from test_universe_import import BSE, FILE, HDFC_BANK, HEADER, run, without
from test_upstox_catalogue import catalogue_file

from alphapulse.api import create_app
from alphapulse.models import AuditLog, IndexImport, RawArtifact
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe_api import MAX_FILE_BYTES
from alphapulse.upstox import InstrumentsFile
from alphapulse.upstox.catalogue import sync_instruments

# Three days after the fixture's file, so an upload can carry a later date.
NOW = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)
CSV = {"content-type": "text/csv"}


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        run(session, RawStore(tmp_path), FILE, date(2026, 11, 17))
        session.commit()
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: NOW)
    with api_client(app) as client:
        yield client


def audit(engine: Engine, isin: str) -> list[tuple[str, object, object]]:
    with Session(engine) as session:
        entries = session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_id == isin, AuditLog.actor == "user")
            .order_by(AuditLog.id)
        )
        return [(entry.action, entry.before, entry.after) for entry in entries]


def upload(client: TestClient, content: bytes, as_of: str, **headers: str) -> dict[str, object]:
    response = client.post(
        "/api/universe/imports",
        params={"as_of": as_of, "file_name": "ind_nifty500list.csv"},
        content=content,
        headers=CSV | headers,
    )
    return {"status": response.status_code, **response.json()}


def stored(engine: Engine) -> tuple[int, int]:
    """Imports and raw artifacts recorded, to show a refused upload left nothing behind."""
    with Session(engine) as session:
        return (
            session.scalar(select(func.count()).select_from(IndexImport)) or 0,
            session.scalar(select(func.count()).select_from(RawArtifact)) or 0,
        )


def member(body: dict[str, object], isin: str) -> dict[str, object]:
    members = body["members"]
    assert isinstance(members, list)
    return next(m for m in members if m["isin"] == isin)


def test_the_universe_lists_members_with_sector_basis_and_reason(client: TestClient) -> None:
    body = client.get("/api/universe").json()

    assert body["index_code"] == "NIFTY 500"
    assert len(body["members"]) == 500
    assert member(body, HDFC_BANK) == {
        "isin": HDFC_BANK,
        "symbol": "HDFCBANK",
        "name": "HDFC Bank Ltd.",
        "sector_code": "banks",
        "basis": "name_rule",
        "reason": "Financial Services; the name contains 'Bank'",
        "nse_industry": "Financial Services",
        "member_since": "2026-11-17",
        "cap": {"status": "not_loaded"},
        "on_upstox": False,
    }
    assert body["cap_list"] is None
    latest = body["latest_import"]
    assert (latest["as_of"], latest["members"], latest["added"], latest["skipped"]) == (
        "2026-11-17",
        500,
        500,
        1,
    )
    assert latest["artifact"]["name"] == "ind_nifty500list.csv"


def test_members_show_whether_upstox_lists_them_once_synced(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    body = client.get("/api/universe").json()
    assert body["on_upstox"] is None
    assert not any(m["on_upstox"] for m in body["members"])

    listed = [m["isin"] for m in body["members"] if m["isin"] != BSE]
    with Session(clean_ops) as session:
        file = InstrumentsFile(catalogue_file(listed), last_modified=None)
        sync_instruments(session, RawStore(tmp_path / "upstox"), file, NOW)
        session.commit()

    body = client.get("/api/universe").json()
    assert body["on_upstox"] == 499
    assert member(body, BSE)["on_upstox"] is False
    assert member(body, HDFC_BANK)["on_upstox"] is True


def test_sectors_come_in_order_with_member_and_review_counts(client: TestClient) -> None:
    sectors = client.get("/api/universe").json()["sectors"]

    assert sectors[0]["code"] == "banks"
    it = next(s for s in sectors if s["code"] == "it")
    assert (it["members"], it["to_review"]) == (25, 0)
    assert sum(s["to_review"] for s in sectors) == 98
    assert sum(s["members"] for s in sectors) == 500


def test_choosing_a_sector_makes_it_manual_and_audits_it(
    client: TestClient, clean_ops: Engine
) -> None:
    response = client.put(
        f"/api/universe/instruments/{BSE}/sector", json={"sector_code": "capital_markets"}
    )

    assert response.status_code == 200
    assert (response.json()["sector_code"], response.json()["basis"]) == (
        "capital_markets",
        "manual",
    )
    body = client.get("/api/universe").json()
    assert member(body, BSE)["basis"] == "manual"
    assert audit(clean_ops, BSE) == [
        (
            "place_in_sector",
            {
                "sector": "nbfc",
                "basis": "name_rule",
                "reason": "Financial Services; no name rule matched, so NBFCs until checked",
            },
            {"sector": "capital_markets", "basis": "manual", "reason": "Set by Kushagra"},
        )
    ]


def test_choosing_the_same_sector_again_changes_nothing(
    client: TestClient, clean_ops: Engine
) -> None:
    path = f"/api/universe/instruments/{BSE}/sector"
    client.put(path, json={"sector_code": "capital_markets"})

    again = client.put(path, json={"sector_code": "capital_markets"})

    assert again.status_code == 200
    assert len(audit(clean_ops, BSE)) == 1


def test_confirming_keeps_the_sector_and_records_where_it_came_from(
    client: TestClient, clean_ops: Engine
) -> None:
    response = client.post(
        f"/api/universe/instruments/{HDFC_BANK}/sector/confirm", json={"sector_code": "banks"}
    )

    assert response.status_code == 200
    confirmed = response.json()
    assert (confirmed["sector_code"], confirmed["basis"], confirmed["reason"]) == (
        "banks",
        "manual",
        "Confirmed by Kushagra (Financial Services; the name contains 'Bank')",
    )
    assert member(client.get("/api/universe").json(), HDFC_BANK) == confirmed | {
        "cap": {"status": "not_loaded"},
        "on_upstox": False,
    }
    assert audit(clean_ops, HDFC_BANK) == [
        (
            "confirm_sector",
            {
                "sector": "banks",
                "basis": "name_rule",
                "reason": "Financial Services; the name contains 'Bank'",
            },
            {"sector": "banks", "basis": "manual", "reason": confirmed["reason"]},
        )
    ]


def test_a_confirmation_leaves_the_review_count(client: TestClient) -> None:
    client.post(
        f"/api/universe/instruments/{HDFC_BANK}/sector/confirm", json={"sector_code": "banks"}
    )

    sectors = client.get("/api/universe").json()["sectors"]
    banks = next(s for s in sectors if s["code"] == "banks")
    assert banks["to_review"] == banks["members"] - 1
    assert sum(s["to_review"] for s in sectors) == 97
    assert sum(s["members"] for s in sectors) == 500


def test_confirming_twice_is_recorded_once(client: TestClient, clean_ops: Engine) -> None:
    path = f"/api/universe/instruments/{HDFC_BANK}/sector/confirm"
    first = client.post(path, json={"sector_code": "banks"})

    second = client.post(path, json={"sector_code": "banks"})

    assert (second.status_code, second.json()) == (200, first.json())
    assert len(audit(clean_ops, HDFC_BANK)) == 1


def test_a_confirmation_of_a_sector_that_has_since_changed_is_refused(
    client: TestClient, clean_ops: Engine
) -> None:
    client.put(f"/api/universe/instruments/{BSE}/sector", json={"sector_code": "capital_markets"})

    stale = client.post(
        f"/api/universe/instruments/{BSE}/sector/confirm", json={"sector_code": "nbfc"}
    )

    assert stale.status_code == 409
    assert "Capital markets" in stale.json()["detail"]
    assert member(client.get("/api/universe").json(), BSE)["reason"] == "Set by Kushagra"
    assert [action for action, _before, _after in audit(clean_ops, BSE)] == ["place_in_sector"]


def test_confirming_an_unknown_instrument_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/universe/instruments/INE000000000/sector/confirm", json={"sector_code": "banks"}
    )

    assert response.status_code == 404


def test_a_confirmed_sector_survives_a_later_upload(client: TestClient) -> None:
    client.post(
        f"/api/universe/instruments/{HDFC_BANK}/sector/confirm", json={"sector_code": "banks"}
    )

    result = upload(client, FILE, "2026-11-18")

    assert (result["status"], result["to_review"]) == (201, 97)
    hdfc = member(client.get("/api/universe").json(), HDFC_BANK)
    assert (hdfc["sector_code"], hdfc["basis"]) == ("banks", "manual")


def test_an_unknown_sector_or_instrument_is_refused(client: TestClient) -> None:
    unknown_sector = client.put(
        f"/api/universe/instruments/{BSE}/sector", json={"sector_code": "space"}
    )
    unknown_isin = client.put(
        "/api/universe/instruments/INE000000000/sector", json={"sector_code": "banks"}
    )

    assert (unknown_sector.status_code, unknown_isin.status_code) == (422, 404)


def test_imports_are_listed_newest_first(client: TestClient) -> None:
    (only,) = client.get("/api/universe/imports").json()

    assert (only["as_of"], only["removed"]) == ("2026-11-17", 0)


def test_an_uploaded_file_sets_membership_as_of_its_date(client: TestClient) -> None:
    result = upload(client, without(HDFC_BANK), "2026-11-18")

    assert result["status"] == 201
    assert (
        result["as_of"],
        result["members"],
        result["added"],
        result["removed"],
        result["skipped"],
        result["to_review"],
    ) == ("2026-11-18", 499, 0, 1, 1, 97)
    artifact = result["artifact"]
    assert isinstance(artifact, dict)
    assert artifact["name"] == "ind_nifty500list.csv"
    raw = client.get(f"/api/raw-artifacts/{artifact['id']}/content")
    assert raw.content == without(HDFC_BANK)
    body = client.get("/api/universe").json()
    assert body["latest_import"] == {k: v for k, v in result.items() if k in body["latest_import"]}
    assert HDFC_BANK not in {m["isin"] for m in body["members"]}


@pytest.mark.parametrize(
    ("content", "as_of", "status", "message"),
    [
        (FILE, "2026-11-17", 409, "date order"),
        (FILE, "2026-11-21", 422, "future"),
        (HEADER + b"X Ltd.,Capital Goods,X,EQ,US0378331005\n", "2026-11-18", 422, "ISIN"),
        (HEADER + b"X Ltd.,Space Mining,X,EQ,INE467B01029\n", "2026-11-18", 422, "Space Mining"),
        (HEADER + b"Caf\xe9 Ltd.,Capital Goods,X,EQ,INE467B01029\n", "2026-11-18", 422, "UTF-8"),
        (b"Symbol,ISIN\nTCS,INE467B01029\n", "2026-11-18", 422, "header"),
    ],
)
def test_a_refused_upload_changes_nothing(
    client: TestClient, clean_ops: Engine, content: bytes, as_of: str, status: int, message: str
) -> None:
    before = stored(clean_ops)

    result = upload(client, content, as_of)

    assert result["status"] == status
    assert message in str(result["detail"])
    assert stored(clean_ops) == before
    assert client.get("/api/universe").json()["latest_import"]["as_of"] == "2026-11-17"


def test_an_upload_over_the_size_limit_is_refused_before_it_is_read(
    client: TestClient, clean_ops: Engine
) -> None:
    before = stored(clean_ops)
    too_big = FILE + b" " * (MAX_FILE_BYTES - len(FILE) + 1)

    declared = upload(client, too_big, "2026-11-18")
    streamed = client.post(
        "/api/universe/imports",
        params={"as_of": "2026-11-18", "file_name": "big.csv"},
        content=iter([too_big[:MAX_FILE_BYTES], too_big[MAX_FILE_BYTES:]]),
        headers=CSV,
    )

    assert declared["status"] == 413
    assert "content-length" not in streamed.request.headers
    assert streamed.status_code == 413
    assert stored(clean_ops) == before


def test_a_file_at_the_size_limit_is_read(client: TestClient) -> None:
    padded = FILE + b"\n" * (MAX_FILE_BYTES - len(FILE))

    assert upload(client, padded, "2026-11-18")["status"] == 201


def test_an_upload_must_be_sent_as_csv(client: TestClient) -> None:
    result = upload(client, FILE, "2026-11-18", **{"content-type": "text/plain"})

    assert result["status"] == 415
