from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import ELSS_CODE, NOW, RELIANCE, TCS, close, instrument, listed_action, nav, scheme
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import AuditLog
from alphapulse.models.enums import ListedAction, SchemeTaxClass
from alphapulse.settings import Settings
from alphapulse.tax.rules import sync_tax_rules


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        reliance = instrument(session, RELIANCE, "RELIANCE")
        instrument(session, TCS, "TCS")
        close(session, reliance, date(2026, 11, 19), "1250")
        elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
        nav(session, elss, date(2026, 11, 19), "50")
        listed_action(session, tmp_path, reliance, ListedAction.SPLIT, date(2026, 6, 2), (1, 2))
        sync_tax_rules(session, now=NOW)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def buy(client: TestClient, account: int, **fields: Any) -> Any:
    body = {
        "account_id": account,
        "type": "buy",
        "trade_date": "2025-01-10",
        "quantity": "10",
        "price": "1000",
        "fees": "10",
        "stt_paid": True,
    } | fields
    return client.post("/api/transactions", json=body)


def test_a_book_entered_through_the_api_shows_in_holdings_and_lots(
    client: TestClient, clean_ops: Engine
) -> None:
    demat = ok(
        client.post(
            "/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "Main"}
        )
    )
    units = ok(
        client.post(
            "/api/accounts", json={"kind": "folio", "institution": "Test AMC", "number": "123/45"}
        )
    )
    renamed = ok(client.patch(f"/api/accounts/{demat['id']}", json={"number": "Long term"}))
    assert (renamed["number"], renamed["kind"]) == ("Long term", "demat")

    first = ok(buy(client, demat["id"], isin=RELIANCE))
    assert (first["amount"], first["quantity"], first["editable"]) == ("10000.0000", "10", True)
    ok(
        buy(
            client,
            demat["id"],
            isin=RELIANCE,
            type="sell",
            trade_date="2025-09-01",
            quantity="4",
            price="1300",
            fees="4",
        )
    )
    ok(
        buy(
            client,
            units["id"],
            amfi_code=ELSS_CODE,
            quantity="100.5",
            price="40",
            fees="0",
            stt_paid=False,
        )
    )

    split = ok(
        client.post(
            "/api/corporate-actions",
            json={
                "isin": RELIANCE,
                "type": "split",
                "ex_date": "2026-06-02",
                "ratio_from": 1,
                "ratio_to": 2,
            },
        )
    )
    assert split["raw_artifact_id"] is not None and split["source"] == "manual"
    (listed,) = ok(client.get("/api/corporate-actions/listed", params={"isin": RELIANCE}))
    assert listed["entered_id"] == split["id"]

    holdings = ok(client.get("/api/holdings"))
    assert holdings["as_of"] == "2026-11-20"
    reliance = holdings["accounts"][0]["holdings"][0]
    assert {k: reliance[k] for k in ("key", "quantity", "invested", "value", "gain", "weight")} == {
        "key": RELIANCE,
        "quantity": "12",
        "invested": "6006.0000",
        "value": "15000.0000",
        "gain": "8994.0000",
        "weight": "74.9064",
    }
    assert reliance["price"] == {
        "kind": "close",
        "value": "1250.00000000",
        "day": "2026-11-19",
        "stale": None,
    }
    assert reliance["pending_actions"] == [] and reliance["xirr"]["percent"] is not None
    fund_row = holdings["accounts"][1]["holdings"][0]
    assert (fund_row["key"], fund_row["value"], fund_row["asset_class"]) == (
        str(ELSS_CODE),
        "5025.0000",
        "equity_oriented_fund",
    )
    assert holdings["totals"]["value"] == "20025.0000"

    lots = ok(client.get(f"/api/holdings/{RELIANCE}/lots"))
    (sheet,) = lots["accounts"]
    assert lots["tax_asset_class"] == "listed_equity_share"
    assert [
        (lot["acquired_on"], lot["remaining_quantity"], lot["unit_cost"], lot["term"]["term"])
        for lot in sheet["open_lots"]
    ] == [("2025-01-10", "12", "500.00000000", "long")]
    assert sheet["open_lots"][0]["origin"].startswith(
        "Split 1:2 on 2 Jun 2026, from buy on 10 Jan 2025"
    )
    assert [(m["quantity"], m["gain"]) for m in sheet["matches"]] == [("4", "1192.0000")]
    fund_lots = ok(client.get(f"/api/holdings/{ELSS_CODE}/lots"))
    assert fund_lots["accounts"][0]["open_lots"][0]["locked_until"] == "2028-01-10"

    with Session(clean_ops) as session:
        actions = session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all()
    assert actions[-7:] == [
        "account_create",
        "account_create",
        "account_rename",
        "transaction_add",
        "transaction_add",
        "transaction_add",
        "corporate_action_add",
    ]


def test_refusals_answer_with_the_reason_and_change_nothing(client: TestClient) -> None:
    demat = ok(
        client.post(
            "/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "Main"}
        )
    )
    first = ok(buy(client, demat["id"], isin=RELIANCE))

    oversell = buy(
        client, demat["id"], isin=RELIANCE, type="sell", trade_date="2025-02-10", quantity="11"
    )
    assert oversell.status_code == 409
    assert oversell.json()["detail"] == (
        "This sell of 11 units on 10 Feb 2025 would sell 1 unit more than the lots hold that "
        "day, 10 units."
    )

    fraction = buy(client, demat["id"], isin=RELIANCE, quantity="1.5")
    assert fraction.status_code == 422 and "whole number" in fraction.json()["detail"]
    floaty = buy(client, demat["id"], isin=RELIANCE, quantity=1.5)
    assert floaty.status_code == 422
    both = buy(client, demat["id"], isin=RELIANCE, amfi_code=ELSS_CODE)
    assert both.status_code == 422
    assert buy(client, 999, isin=RELIANCE).status_code == 404
    duplicate = client.post(
        "/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "Main"}
    )
    assert duplicate.status_code == 409

    ok(buy(client, demat["id"], isin=RELIANCE, type="sell", trade_date="2025-09-01", quantity="8"))
    shrink = client.put(
        f"/api/transactions/{first['id']}",
        json={
            "type": "buy",
            "trade_date": "2025-01-10",
            "quantity": "5",
            "price": "1000",
            "fees": "10",
            "stt_paid": True,
        },
    )
    assert (
        shrink.status_code == 409 and "The sell of 8 units on 1 Sep 2025" in shrink.json()["detail"]
    )
    removed = client.delete(f"/api/transactions/{first['id']}")
    assert removed.status_code == 409

    rows = ok(client.get("/api/transactions"))
    assert [(row["type"], row["quantity"]) for row in rows] == [("sell", "8"), ("buy", "10")]
    future = client.post(
        "/api/corporate-actions",
        json={
            "isin": RELIANCE,
            "type": "bonus",
            "ex_date": "2026-12-01",
            "ratio_from": 1,
            "ratio_to": 1,
        },
    )
    assert future.status_code == 422 and "after today" in future.json()["detail"]


def test_an_edit_and_a_delete_rebuild_the_holding(client: TestClient) -> None:
    demat = ok(
        client.post(
            "/api/accounts", json={"kind": "demat", "institution": "Groww", "number": "Main"}
        )
    )
    first = ok(buy(client, demat["id"], isin=RELIANCE))
    second = ok(buy(client, demat["id"], isin=RELIANCE, trade_date="2025-02-10", quantity="5"))

    edited = ok(
        client.put(
            f"/api/transactions/{first['id']}",
            json={
                "type": "buy",
                "trade_date": "2025-01-10",
                "quantity": "20",
                "price": "990",
                "fees": "0",
                "stt_paid": True,
                "note": "fixed",
            },
        )
    )
    assert (edited["amount"], edited["note"]) == ("19800.0000", "fixed")
    assert client.delete(f"/api/transactions/{second['id']}").status_code == 204

    holding = ok(client.get("/api/holdings"))["accounts"][0]["holdings"][0]
    assert (holding["quantity"], holding["invested"]) == ("20", "19800.0000")
    assert client.get("/api/holdings/INE000000000/lots").status_code == 404


def test_search_finds_instruments_and_schemes(client: TestClient) -> None:
    found = ok(client.get("/api/ledger/instruments", params={"q": "relia"}))
    assert [(row["isin"], row["has_bars"]) for row in found] == [(RELIANCE, True)]
    schemes = ok(client.get("/api/ledger/schemes", params={"q": str(ELSS_CODE)}))
    assert [(row["amfi_code"], row["tax_class"]) for row in schemes] == [
        (ELSS_CODE, "equity_oriented_fund")
    ]
