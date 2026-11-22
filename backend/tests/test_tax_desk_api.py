import csv
import io
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import ELSS_CODE, NOW, RELIANCE, TCS, close, instrument, nav, scheme
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import AuditLog, Transaction
from alphapulse.models.enums import SchemeTaxClass
from alphapulse.settings import Settings
from alphapulse.tax.rules import sync_tax_rules


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        reliance = instrument(session, RELIANCE, "RELIANCE")
        close(session, reliance, date(2026, 11, 19), "1250")
        elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
        nav(session, elss, date(2026, 11, 19), "50")
        sync_tax_rules(session, now=NOW)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def account(client: TestClient, kind: str, institution: str, number: str) -> int:
    body = {"kind": kind, "institution": institution, "number": number}
    return int(ok(client.post("/api/accounts", json=body))["id"])


def add(client: TestClient, account_id: int, **fields: Any) -> None:
    body = {
        "account_id": account_id,
        "type": "buy",
        "trade_date": "2026-06-01",
        "quantity": "10",
        "price": "1000",
        "fees": "10",
        "stt_paid": True,
    } | fields
    ok(client.post("/api/transactions", json=body))


def test_a_preview_sends_lots_tax_and_working_as_exact_text(
    client: TestClient, clean_ops: Engine
) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE)
    with Session(clean_ops) as session:
        audits = session.scalar(select(func.count()).select_from(AuditLog))

    body = ok(
        client.post(
            "/api/tax/preview", json={"account_id": demat, "target": RELIANCE, "quantity": "10"}
        )
    )

    assert (body["sale_date"], body["financial_year"], body["quantity"]) == (
        "2026-11-20",
        2026,
        "10",
    )
    assert body["price"] == {
        "value": "1250.00000000",
        "source": "close",
        "day": "2026-11-19",
        "stale": None,
    }
    (lot,) = body["lots"]
    assert (lot["gain"], lot["term"]["term"], lot["days_to_long_term"], lot["tax"]) == (
        "2490.0000",
        "short",
        194,
        "estimated",
    )
    (bucket,) = body["estimate"]["buckets"]
    assert bucket["rule"]["code"] == "listed_equity_share.stcg.2024-07-23"
    assert bucket["rule"]["sources"] and bucket["rule"]["verified_on"] == "2026-11-20"
    assert (bucket["rate_percent"], bucket["rate_from"], bucket["tax"]) == (
        "20",
        "rule",
        "498.0000",
    )
    assert (body["estimate"]["cess"], body["estimate"]["total"]) == ("19.9200", "517.9200")
    assert body["totals"] == [
        {
            "term": "short",
            "quantity": "10",
            "proceeds": "12500.0000",
            "cost": "10010.0000",
            "gain": "2490.0000",
            "parts": 1,
        }
    ]
    assert body["exit_load"] is None and "not tax advice" in body["disclaimer"]
    with Session(clean_ops) as session:
        assert session.scalar(select(func.count()).select_from(AuditLog)) == audits
        assert session.scalar(select(func.count()).select_from(Transaction)) == 1


def test_a_scheme_preview_names_the_missing_exit_load_and_the_lock(client: TestClient) -> None:
    units = account(client, "folio", "Test AMC", "123/45")
    add(
        client,
        units,
        amfi_code=ELSS_CODE,
        trade_date="2024-03-15",
        price="40",
        fees="0",
        stt_paid=False,
    )

    body = ok(
        client.post(
            "/api/tax/preview",
            json={"account_id": units, "target": str(ELSS_CODE), "quantity": "10"},
        )
    )

    assert body["exit_load"] is None
    assert body["exit_load_note"].startswith("Exit load: not entered for this scheme")
    assert body["exit_load_total"] == "0"
    (lot,) = body["lots"]
    assert (lot["locked"], lot["locked_until"], lot["tax"]) == (True, "2027-03-15", "locked")
    assert body["locked_quantity"] == "10.000000"
    assert "until 15 Mar 2027" in body["locked_note"]
    assert body["totals"] == []


@pytest.mark.parametrize(
    ("fields", "code", "detail"),
    [
        ({"quantity": "11"}, 422, "The account holds 10 units, fewer than the 11 asked."),
        ({"quantity": "ten"}, 422, "The quantity is not a number."),
        ({"target": "INE000000000"}, 404, "No instrument or scheme is INE000000000."),
        ({"account_id": 999}, 404, "No account has id 999."),
    ],
)
def test_a_preview_refused_says_why(
    client: TestClient, fields: dict[str, Any], code: int, detail: str
) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE)

    response = client.post(
        "/api/tax/preview",
        json={"account_id": demat, "target": RELIANCE, "quantity": "10"} | fields,
    )

    assert (response.status_code, response.json()["detail"]) == (code, detail)


def test_realised_gains_for_the_year_by_class_and_term(client: TestClient) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE)
    add(
        client,
        demat,
        isin=RELIANCE,
        type="sell",
        trade_date="2026-09-01",
        quantity="4",
        price="1300",
        fees="4",
    )

    body = ok(client.get("/api/tax/realised"))
    earlier = ok(client.get("/api/tax/realised", params={"fy": 2025}))

    assert (body["financial_year"], body["start"], body["before"]) == (
        2026,
        "2026-04-01",
        "2027-04-01",
    )
    assert body["groups"] == [
        {"tax_asset_class": "listed_equity_share", "term": "short", "gain": "1192.0000", "parts": 1}
    ]
    (part,) = body["parts"]
    assert (part["sold_on"], part["account"]["id"], part["key"]) == ("2026-09-01", demat, RELIANCE)
    assert part["section"].startswith("111A")
    assert body["years"] == [2026]
    assert body["year"]["tax"]["total"] == "247.9360"
    assert earlier["parts"] == [] and earlier["year"]["tax"]["total"] == "0.0000"


def profile_with(client: TestClient, **fields: str) -> None:
    saved = ok(client.get("/api/tax/profile"))
    changed = {name: value for name, value in saved.items() if name != "updated_at"}
    ok(client.put("/api/tax/profile", json=changed | fields))


def test_the_realised_year_is_a_same_day_previews_year_without_its_sale(
    client: TestClient,
) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE, price="1300")
    add(client, demat, isin=RELIANCE, type="sell", trade_date="2026-09-01", quantity="4")
    profile_with(
        client,
        realised_stcg_equity="10000",
        realised_ltcg_equity="200000",
        short_term_loss_carried="2000",
        long_term_loss_carried="5000",
    )

    realised = ok(client.get("/api/tax/realised"))["year"]
    previewed = ok(
        client.post(
            "/api/tax/preview", json={"account_id": demat, "target": RELIANCE, "quantity": "6"}
        )
    )["year"]

    assert realised["tax"] == previewed["without_sale"]
    assert [(item["source"], item["gain"]) for item in realised["profile_items"]] == [
        ("profile", "10000.0000"),
        ("profile", "200000.0000"),
    ]
    assert (realised["short_carried_in"], realised["long_carried_in"]) == ("2000.0000", "5000.0000")
    assert realised["covered_total"] == realised["tax"]["total"]
    assert {rule["code"] for rule in realised["rules"]} >= {"set_off.short_term"}


def test_a_realised_part_that_cannot_be_estimated_nulls_the_years_total(
    client: TestClient,
) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE, price="1000", fees="0")
    add(
        client,
        demat,
        isin=RELIANCE,
        price="1000",
        fees="0",
        stt_paid=False,
        trade_date="2026-06-02",
    )
    add(
        client,
        demat,
        isin=RELIANCE,
        type="sell",
        trade_date="2026-09-01",
        quantity="20",
        price="1300",
        fees="0",
    )

    body = ok(client.get("/api/tax/realised"))

    # The first lot: 10 x 300 = 3,000 short-term under 111A at 20% = 600, cess 24. The second
    # has no STT on its purchase, so its 3,000 cannot be estimated and the year has no total.
    tax = body["year"]["tax"]
    assert (tax["complete"], tax["total"], body["year"]["covered_total"]) == (
        False,
        None,
        "624.0000",
    )
    assert len(tax["cannot_estimate"]) == 1 and "STT" in tax["cannot_estimate"][0]
    assert body["groups"] == [
        {"tax_asset_class": "listed_equity_share", "term": "short", "gain": "6000.0000", "parts": 2}
    ]
    assert [part["tax"] for part in body["parts"]] == ["estimated", "cannot_estimate"]


def test_a_year_before_the_stored_rules_shows_its_gains_and_cannot_estimate(
    client: TestClient,
) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE, trade_date="2021-06-01", price="1000", fees="0")
    add(
        client,
        demat,
        isin=RELIANCE,
        type="sell",
        trade_date="2022-09-01",
        quantity="4",
        price="1300",
        fees="0",
    )

    body = ok(client.get("/api/tax/realised", params={"fy": 2022}))

    assert body["years"] == [2022, 2026]
    assert [(group["term"], group["gain"]) for group in body["groups"]] == [(None, "1200.0000")]
    (part,) = body["parts"]
    assert (part["tax"], part["section"]) == ("cannot_estimate", None)
    assert body["year"]["tax"]["total"] is None
    assert body["year"]["covered_total"] == "0.0000"


def test_a_preview_sends_the_year_after_set_off_as_exact_text(client: TestClient) -> None:
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE, price="1300")
    saved = ok(client.get("/api/tax/profile"))
    changed = {name: value for name, value in saved.items() if name != "updated_at"}
    changed |= {"realised_stcg_equity": "10000", "short_term_loss_carried": "2000"}
    ok(client.put("/api/tax/profile", json=changed))

    body = ok(
        client.post(
            "/api/tax/preview", json={"account_id": demat, "target": RELIANCE, "quantity": "10"}
        )
    )

    year = body["year"]
    assert [(item["source"], item["gain"]) for item in year["items"]] == [
        ("profile", "10000.0000"),
        ("sale", "-510.0000"),
    ]
    # Without the sale: 10,000 less the 2,000 carried in = 8,000 at 20% = 1,600, cess 64.
    assert year["without_sale"]["total"] == "1664.0000"
    # With it: the sale's 510 nets inside the 111A gain, then the 2,000 carried in is set off.
    # 7,490 at 20% = 1,498, cess 59.92, total 1,557.92, so the sale lowers the year's tax by
    # 106.08.
    with_sale = year["with_sale"]
    assert [(step["loss"], step["amount"], step["rule"]) for step in with_sale["steps"]] == [
        ("short_carried", "2000.0000", "carry_forward.before_2026"),
    ]
    (line,) = with_sale["charges"]
    assert (line["charge"]["section"], line["netted"], line["taxable"], line["tax"]) == (
        "111A of the Income-tax Act, 1961; 196 of the Income-tax Act, 2025 from 1 Apr 2026",
        "510.0000",
        "7490.0000",
        "1498.0000",
    )
    assert (with_sale["total"], year["sale_tax"]) == ("1557.9200", "-106.0800")
    # Without the sale nothing carried in is left over either, so the sale carries nothing.
    assert (year["short_carry_added"], year["long_carry_added"]) == ("0.0000", "0.0000")
    assert (with_sale["short_carried_forward"], with_sale["long_carried_forward"]) == (
        "0.0000",
        "0.0000",
    )
    codes = {rule["code"] for rule in year["rules"]}
    assert {"set_off.short_term", "carry_forward.before_2026"} <= codes
    assert all(rule["sources"] and rule["status"] == "verified" for rule in year["rules"])


def test_the_realised_parts_download_as_csv_with_exact_text(
    client: TestClient, clean_ops: Engine
) -> None:
    with Session(clean_ops) as session, session.begin():
        instrument(session, TCS, "=TCS")
    demat = account(client, "demat", "Groww", "Main")
    add(client, demat, isin=RELIANCE)
    add(
        client,
        demat,
        isin=RELIANCE,
        type="sell",
        trade_date="2026-09-01",
        quantity="4",
        price="1300",
        fees="4",
    )
    add(client, demat, isin=TCS, price="500", fees="0")
    add(
        client,
        demat,
        isin=TCS,
        type="sell",
        trade_date="2026-10-01",
        quantity="2",
        price="400",
        fees="0",
    )

    response = client.get("/api/tax/realised.csv")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == (
        'attachment; filename="realised-gains-fy-2026-27.csv"'
    )
    header, *rows = csv.reader(io.StringIO(response.text))
    assert header[:3] == ["sold_on", "sale_transaction_id", "account"]
    assert len(rows) == 2
    reliance, tcs = (dict(zip(header, row, strict=True)) for row in rows)
    # RELIANCE: 4 x 1,300 = 5,200 less 4 sale fees, 4 x 1,000 cost and 4 of the 10 buying fees.
    assert {
        name: reliance[name] for name in ("account", "quantity", "proceeds", "cost", "gain")
    } == {
        "account": "Groww demat, Main",
        "quantity": "4",
        "proceeds": "5200.0000",
        "cost": "4000.0000",
        "gain": "1192.0000",
    }
    assert (reliance["term"], reliance["stt_paid"], reliance["tax"]) == (
        "short",
        "true",
        "estimated",
    )
    assert reliance["section"].startswith("111A") and reliance["cannot_estimate"] == ""
    # TCS: 2 x 400 = 800 against 2 x 500 = 1,000, a loss of 200; its name would run as a formula.
    assert (tcs["gain"], tcs["name"], tcs["symbol"]) == ("-200.0000", "'=TCS Ltd", "'=TCS")
