"""The research universe over HTTP: members by sector, imports and sector choices."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_universe_import import BSE, FILE, HDFC_BANK, NOW, run

from alphapulse.api import create_app
from alphapulse.models import AuditLog
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        run(session, RawStore(tmp_path), FILE, date(2026, 11, 17))
        session.commit()
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: NOW)
    with TestClient(app) as client:
        yield client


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
    }
    latest = body["latest_import"]
    assert (latest["as_of"], latest["members"], latest["added"], latest["skipped"]) == (
        "2026-11-17",
        500,
        500,
        1,
    )
    assert latest["artifact"]["name"] == "ind_nifty500list.csv"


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
    with Session(clean_ops) as session:
        entry = session.scalars(
            select(AuditLog).where(AuditLog.entity_id == BSE, AuditLog.actor == "user")
        ).one()
    assert (entry.before, entry.after) == (
        {"sector": "nbfc", "basis": "name_rule"},
        {"sector": "capital_markets", "basis": "manual"},
    )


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
