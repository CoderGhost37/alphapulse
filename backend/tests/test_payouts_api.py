"""Exit loads and dividend payouts through the API: entered, edited and cleared or deleted,
each audited, and payouts in Holdings and XIRR against a hand case.

The clock is 20 Nov 2026 16:00 IST.
"""

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import ELSS_CODE, NOW, RELIANCE, close, instrument, nav, scheme
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import AuditLog
from alphapulse.models.enums import SchemeTaxClass
from alphapulse.settings import Settings
from alphapulse.tax.rules import sync_tax_rules

IDCW_CODE = 140000
URL = "https://example.com/sid.pdf"


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        reliance = instrument(session, RELIANCE, "RELIANCE")
        close(session, reliance, date(2026, 11, 19), "1250")
        payer = scheme(
            session, IDCW_CODE, "Equity Fund IDCW", SchemeTaxClass.EQUITY_ORIENTED_FUND, None
        )
        nav(session, payer, date(2026, 11, 20), "10")
        scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
        sync_tax_rules(session, now=NOW)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def account(client: TestClient, kind: str) -> int:
    body = {"kind": kind, "institution": "Test", "number": kind}
    return int(ok(client.post("/api/accounts", json=body))["id"])


def buy(client: TestClient, account_id: int, **fields: Any) -> int:
    body = {
        "account_id": account_id,
        "type": "buy",
        "trade_date": "2024-11-20",
        "quantity": "1000",
        "price": "10",
        "fees": "0",
        "stt_paid": False,
    } | fields
    return int(ok(client.post("/api/transactions", json=body))["id"])


def audits(clean_ops: Engine, entity_type: str) -> list[AuditLog]:
    with Session(clean_ops) as session:
        return list(
            session.scalars(
                select(AuditLog).where(AuditLog.entity_type == entity_type).order_by(AuditLog.id)
            )
        )


def holding(client: TestClient, key: str) -> Any:
    body = ok(client.get("/api/holdings"))
    rows = [row for group in body["accounts"] for row in group["holdings"] if row["key"] == key]
    (row,) = rows
    return row, body["totals"]


def test_an_idcw_payout_enters_xirr_and_income(client: TestClient, clean_ops: Engine) -> None:
    folio = account(client, "folio")
    buy(client, folio, amfi_code=IDCW_CODE)
    before, _ = holding(client, str(IDCW_CODE))
    # Bought 1,000 units at ₹10 on 20 Nov 2024, worth ₹10,000 today: 0%.
    assert Decimal(before["xirr"]["percent"]) == 0

    paid = ok(
        client.post(
            "/api/payouts",
            json={
                "account_id": folio,
                "amfi_code": IDCW_CODE,
                "paid_on": "2025-11-20",
                "amount": "1000",
                "tds": "100",
            },
        )
    )

    assert (paid["amount"], paid["tds"], paid["received"], paid["editable"]) == (
        "1000.0000",
        "100.0000",
        "900.0000",
        True,
    )
    row, totals = holding(client, str(IDCW_CODE))
    # Flows -10,000 on 20 Nov 2024, +1,000 gross 365 days later, +10,000 value 730 days later.
    # With x = 1 + r: 10,000x² - 1,000x - 10,000 = 0, so x = (1,000 + √401,000,000) / 20,000
    # = 1.05124922, an XIRR of 5.1249%.
    assert row["xirr"]["percent"] == "5.1249"
    assert [flow["amount"] for flow in row["xirr"]["flows"]] == [
        "-10000.0000",
        "1000.0000",
        "10000.0000",
    ]
    assert "gross before ₹100 TDS" in row["xirr"]["flows"][1]["what"]
    assert (row["income"], row["income_tds"], row["payouts"]) == ("1000.0000", "100.0000", 1)
    assert (totals["income"], totals["income_tds"]) == ("1000.0000", "100.0000")

    ok(
        client.put(
            f"/api/payouts/{paid['id']}",
            json={"paid_on": "2025-11-20", "amount": "1000", "tds": "0"},
        )
    )
    assert client.delete(f"/api/payouts/{paid['id']}").status_code == 204
    assert ok(client.get("/api/payouts")) == []
    after, _ = holding(client, str(IDCW_CODE))
    assert Decimal(after["xirr"]["percent"]) == 0

    rows = audits(clean_ops, "cash_flow")
    assert [r.action for r in rows] == ["payout_add", "payout_edit", "payout_delete"]
    assert rows[0].after is not None and rows[0].after["tds"] == "100"
    assert rows[1].before is not None and rows[1].after is not None
    assert (rows[1].before["tds"], rows[1].after["tds"]) == ("100", "0")
    assert rows[2].after is None


def test_a_share_dividend_goes_on_a_demat_holding(client: TestClient) -> None:
    demat = account(client, "demat")
    buy(client, demat, isin=RELIANCE, quantity="10", price="1000", stt_paid=True)

    paid = ok(
        client.post(
            "/api/payouts",
            json={"account_id": demat, "isin": RELIANCE, "paid_on": "2025-08-14", "amount": "55"},
        )
    )

    assert (paid["label"], paid["tds"], paid["received"]) == ("RELIANCE", "0.0000", "55.0000")
    row, _ = holding(client, RELIANCE)
    assert row["income"] == "55.0000"


@pytest.mark.parametrize(
    ("fields", "status", "message"),
    [
        ({"tds": "1001"}, 422, "more than the payout"),
        ({"amount": "0"}, 422, "must be above 0"),
        ({"amount": "1.00001"}, 422, "at most 4"),
        ({"paid_on": "2026-11-21"}, 422, "after today"),
        ({"paid_on": "2024-11-19"}, 409, "was first held in this account"),
        ({"isin": RELIANCE, "amfi_code": None}, 422, "not a folio"),
        ({"amfi_code": ELSS_CODE}, 409, "has no transaction in Tax Saver Fund"),
        ({"amfi_code": 1}, 404, "No scheme has the AMFI code 1"),
    ],
)
def test_a_wrong_payout_is_refused_with_the_reason(
    client: TestClient, clean_ops: Engine, fields: dict[str, Any], status: int, message: str
) -> None:
    folio = account(client, "folio")
    buy(client, folio, amfi_code=IDCW_CODE)
    if "isin" in fields:
        demat = account(client, "demat")
        buy(client, demat, isin=RELIANCE, quantity="1", price="1000", stt_paid=True)
    body = {
        "account_id": folio,
        "amfi_code": IDCW_CODE,
        "paid_on": "2025-11-20",
        "amount": "1000",
    } | fields

    response = client.post("/api/payouts", json=body)

    assert response.status_code == status, response.text
    assert message in response.json()["detail"]
    assert audits(clean_ops, "cash_flow") == []


def test_the_last_transaction_cannot_go_before_its_payouts(client: TestClient) -> None:
    folio = account(client, "folio")
    first = buy(client, folio, amfi_code=IDCW_CODE)
    ok(
        client.post(
            "/api/payouts",
            json={
                "account_id": folio,
                "amfi_code": IDCW_CODE,
                "paid_on": "2025-11-20",
                "amount": "10",
            },
        )
    )

    refused = client.delete(f"/api/transactions/{first}")

    assert refused.status_code == 409
    assert "Delete the payouts first" in refused.json()["detail"]
    second = buy(client, folio, amfi_code=IDCW_CODE, trade_date="2025-01-10")
    assert client.delete(f"/api/transactions/{second}").status_code == 204


def test_an_exit_load_is_entered_read_and_cleared(client: TestClient, clean_ops: Engine) -> None:
    empty = ok(client.get(f"/api/exit-loads/{IDCW_CODE}"))
    assert empty["schedule"] is None
    assert "No exit load is entered" in empty["not_entered"]
    body = {
        "unit": "days",
        "tiers": [{"within": 365, "load_percent": "1"}],
        "document_url": URL,
        "checked_on": "2026-11-20",
        "note": "10% of units free each year",
    }

    entered = ok(client.put(f"/api/exit-loads/{IDCW_CODE}", json=body))

    schedule = entered["schedule"]
    assert schedule["tiers"] == [{"within": 365, "load_percent": "1.0000"}]
    assert schedule["summary"] == "1% within 365 days; nil after 365 days."
    assert (schedule["note"], entered["not_entered"]) == ("10% of units free each year", None)
    assert [row["amfi_code"] for row in ok(client.get("/api/exit-loads"))] == [IDCW_CODE]
    refused = client.put(
        f"/api/exit-loads/{IDCW_CODE}",
        json=body
        | {"tiers": [{"within": 30, "load_percent": "1"}, {"within": 90, "load_percent": "2"}]},
    )
    assert refused.status_code == 422
    assert "must be below tier 1's" in refused.json()["detail"]
    assert client.put("/api/exit-loads/1", json=body).status_code == 404

    assert client.delete(f"/api/exit-loads/{IDCW_CODE}").status_code == 204
    assert client.delete(f"/api/exit-loads/{IDCW_CODE}").status_code == 404
    assert ok(client.get("/api/exit-loads")) == []
    assert [row.action for row in audits(clean_ops, "exit_load_schedule")] == [
        "exit_load_set",
        "exit_load_clear",
    ]


def test_the_preview_shows_the_load_its_sources_and_proceeds_after_it(client: TestClient) -> None:
    folio = account(client, "folio")
    buy(client, folio, amfi_code=IDCW_CODE, trade_date="2026-06-01")
    ok(
        client.put(
            f"/api/exit-loads/{IDCW_CODE}",
            json={
                "unit": "days",
                "tiers": [{"within": 365, "load_percent": "1"}],
                "document_url": URL,
                "checked_on": "2026-11-20",
            },
        )
    )

    body = ok(
        client.post(
            "/api/tax/preview",
            json={"account_id": folio, "target": str(IDCW_CODE), "quantity": "1000"},
        )
    )

    # 1,000 units at ₹10: ₹10,000, 1% load ₹100, from 2 Jun 2027 nil.
    (lot,) = body["lots"]
    assert lot["load"] == {
        "percent": "1.0000",
        "tier_within": 365,
        "tier_ends_on": "2027-06-01",
        "amount": "100.0000",
        "changes_on": "2027-06-02",
        "days_to_change": 194,
        "next_percent": "0",
        "next_amount": "0.0000",
    }
    assert (lot["exit_load"], lot["gain"]) == ("100.0000", "-100.0000")
    assert (body["exit_load_total"], body["proceeds_after_load"]) == ("100.0000", "9900.0000")
    assert body["exit_load_note"] is None
    assert body["exit_load"]["document_url"] == URL
    assert [source["url"] for source in body["exit_load_sources"]] == [
        "https://www.sebi.gov.in/sebi_data/attachdocs/mar-2026/1774024028162.pdf",
        "https://egazette.gov.in/WriteReadData/2025/265620.pdf",
    ]
    (wait,) = body["load_waiting"]
    assert (wait["on"], wait["days"], wait["change"]) == ("2027-06-02", 194, "-100.0000")
