"""A demerger confirmed and removed through the API. Both companies are made up."""

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import NOW, close, instrument
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.settings import Settings
from alphapulse.tax.rules import sync_tax_rules

MOTHER, SPUN, NOWHERE = "INE0D0A01010", "INE0D0B01018", "INE0D0Z01019"


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        for isin, symbol in ((MOTHER, "MOTHERCO"), (SPUN, "SPUNCO")):
            close(session, instrument(session, isin, symbol), date(2026, 11, 19), "90")
        sync_tax_rules(session, now=NOW)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def demerger(**fields: Any) -> dict[str, Any]:
    return {
        "isin": MOTHER,
        "type": "demerger",
        "ex_date": "2024-01-15",
        "ratio_from": 1,
        "ratio_to": 1,
        "child_isin": SPUN,
        "cost_share_percent": "30.5",
    } | fields


def held(client: TestClient) -> dict[str, tuple[str, str]]:
    """Each holding's quantity and invested cost, by ISIN."""
    book = ok(client.get("/api/holdings"))
    return {
        row["key"]: (row["quantity"], row["invested"])
        for group in book["accounts"]
        for row in group["holdings"]
    }


def test_a_demerger_is_confirmed_shown_and_deleted_through_the_api(client: TestClient) -> None:
    demat = ok(
        client.post(
            "/api/accounts", json={"kind": "demat", "institution": "Zerodha", "number": "Main"}
        )
    )
    ok(
        client.post(
            "/api/transactions",
            json={
                "account_id": demat["id"],
                "isin": MOTHER,
                "type": "buy",
                "trade_date": "2021-03-10",
                "quantity": "10",
                "price": "100",
                "fees": "0",
                "stt_paid": True,
            },
        )
    )
    assert held(client) == {MOTHER: ("10", "1000.0000")}

    entered = ok(client.post("/api/corporate-actions", json=demerger()))

    assert {
        key: entered[key]
        for key in ("isin", "label", "type", "child_isin", "child_label", "cost_share_percent")
    } == {
        "isin": MOTHER,
        "label": "MOTHERCO",
        "type": "demerger",
        "child_isin": SPUN,
        "child_label": "SPUNCO",
        "cost_share_percent": "30.5",
    }
    assert ok(client.get("/api/corporate-actions")) == [entered]
    assert held(client) == {MOTHER: ("10", "695.0000"), SPUN: ("10", "305.0000")}
    (account,) = ok(client.get(f"/api/holdings/{SPUN}/lots"))["accounts"]
    (lot,) = account["open_lots"]
    assert (lot["acquired_on"], lot["available_from"], lot["remaining_cost"], lot["stt_paid"]) == (
        "2021-03-10",
        "2024-01-15",
        "305.0000",
        True,
    )
    assert lot["origin"].startswith(
        "Demerger from MOTHERCO 1:1 on 15 Jan 2024, from buy on 10 Mar 2021 (transaction "
    )
    assert lot["term"]["term"] == "long"

    assert client.delete(f"/api/corporate-actions/{entered['id']}").status_code == 204

    assert held(client) == {MOTHER: ("10", "1000.0000")}
    assert client.get(f"/api/holdings/{SPUN}/lots").status_code == 404
    assert ok(client.get("/api/corporate-actions")) == []


@pytest.mark.parametrize(
    ("fields", "status", "message"),
    [
        ({"child_isin": None}, 422, "needs the share of the company that left"),
        ({"cost_share_percent": None}, 422, "needs the percent of the cost"),
        ({"cost_share_percent": "100"}, 422, "above 0% and below 100%"),
        ({"cost_share_percent": "30.12345"}, 422, "at most 4 decimal places"),
        ({"child_isin": MOTHER}, 422, "cannot be demerged from itself"),
        ({"child_isin": NOWHERE}, 404, "No instrument has the ISIN"),
        ({"type": "split", "ratio_to": 2}, 422, "Only a demerger names another share"),
    ],
)
def test_a_wrong_demerger_is_refused_with_the_reason(
    client: TestClient, fields: dict[str, Any], status: int, message: str
) -> None:
    response = client.post("/api/corporate-actions", json=demerger(**fields))

    assert response.status_code == status, response.text
    assert message in response.json()["detail"]
    assert ok(client.get("/api/corporate-actions")) == []
