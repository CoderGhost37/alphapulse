from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from ledger_seed import (
    BUY,
    ELSS_CODE,
    LIQUID_CODE,
    NOW,
    RELIANCE,
    TCS,
    close,
    demat,
    entry,
    folio,
    fund,
    instrument,
    nav,
    scheme,
    trade,
)
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemeTaxClass
from alphapulse.settings import Settings

INFY = "INE009A01021"


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session, session.begin():
        reliance = instrument(session, RELIANCE, "RELIANCE")
        tcs = instrument(session, TCS, "TCS")
        instrument(session, INFY, "INFY")
        elss = scheme(session, ELSS_CODE, "Tax Saver Fund", SchemeTaxClass.EQUITY_ORIENTED_FUND, 36)
        liquid = scheme(
            session, LIQUID_CODE, "Liquid Fund", SchemeTaxClass.SPECIFIED_DEBT_FUND, None, "Liquid"
        )
        shares, units = demat(session), folio(session)
        trade(session, shares, RELIANCE, entry(BUY, date(2025, 1, 10), "10", "1000"))
        trade(session, shares, TCS, entry(BUY, date(2025, 1, 10), "5", "3000"))
        trade(session, shares, INFY, entry(BUY, date(2025, 1, 10), "2", "1500"))
        fund(session, units, ELSS_CODE, entry(BUY, date(2024, 1, 15), "100", "40", stt_paid=False))
        fund(session, units, LIQUID_CODE, entry(BUY, date(2024, 1, 15), "10", "1000"))
        # A holiday between the two closes: the earlier one is the session before.
        close(session, reliance, date(2026, 11, 14), "1200")
        close(session, reliance, date(2026, 11, 19), "1250")
        close(session, tcs, date(2026, 11, 2), "3100")
        close(session, tcs, date(2026, 11, 3), "3200")
        nav(session, elss, date(2026, 11, 18), "48")
        nav(session, elss, date(2026, 11, 19), "50")
        nav(session, liquid, date(2026, 11, 19), "1100")
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def by_key(holdings: Any) -> dict[str, Any]:
    return {row["key"]: row for group in holdings["accounts"] for row in group["holdings"]}


def test_the_day_change_is_the_latest_price_against_the_one_before(client: TestClient) -> None:
    rows = by_key(ok(client.get("/api/holdings")))

    assert rows[RELIANCE]["day_change"] == {
        "previous": "1200.00000000",
        "previous_day": "2026-11-14",
        "amount": "500.0000",
        "percent": "4.1667",
    }
    assert rows[str(ELSS_CODE)]["day_change"] == {
        "previous": "48.00000000",
        "previous_day": "2026-11-18",
        "amount": "200.0000",
        "percent": "4.1667",
    }
    for key in (RELIANCE, str(ELSS_CODE)):
        assert rows[key]["day_change_missing"] is None


def test_a_holding_without_a_fresh_price_or_an_earlier_one_says_why(client: TestClient) -> None:
    rows = by_key(ok(client.get("/api/holdings")))

    stale, unpriced, single = rows[TCS], rows[INFY], rows[str(LIQUID_CODE)]
    assert stale["day_change"] is None
    assert "3 Nov 2026" in stale["day_change_missing"]
    assert "more than 7 days old" in stale["day_change_missing"]
    assert unpriced["day_change"] is None
    assert unpriced["day_change_missing"] == "There is no price, so there is no day change."
    assert single["day_change"] is None
    assert "No NAV is stored" in single["day_change_missing"]


def test_the_totals_add_the_counted_holdings_against_their_value_before(
    client: TestClient,
) -> None:
    holdings = ok(client.get("/api/holdings"))
    whole = holdings["totals"]

    # 500 + 200 on 12,000 + 4,800 before.
    assert (whole["day_change"], whole["day_change_percent"]) == ("700.0000", "4.1667")
    assert (whole["day_change_counted"], whole["day_change_left_out"]) == (2, 3)
    shares, units = (group["totals"] for group in holdings["accounts"])
    assert (shares["day_change"], shares["day_change_counted"]) == ("500.0000", 1)
    assert (units["day_change"], units["day_change_left_out"]) == ("200.0000", 1)


def test_a_scheme_class_is_settled_by_its_category_or_an_override(
    client: TestClient, clean_ops: Engine
) -> None:
    rows = by_key(ok(client.get("/api/holdings")))
    assert rows[RELIANCE]["class_confirmed"] is None
    assert rows[str(ELSS_CODE)]["class_confirmed"] is True
    assert rows[str(LIQUID_CODE)]["class_confirmed"] is True

    with Session(clean_ops) as session, session.begin():
        liquid = session.scalars(select(Scheme).where(Scheme.amfi_code == LIQUID_CODE)).one()
        session.get_one(
            SchemeTaxClassification, liquid.id
        ).derived_class = SchemeTaxClass.NEEDS_REVIEW
    rows = by_key(ok(client.get("/api/holdings")))
    assert rows[str(LIQUID_CODE)]["class_confirmed"] is False

    ok(
        client.put(
            f"/api/tax/schemes/{LIQUID_CODE}/class",
            json={"tax_class": "specified_debt_fund", "reason": "Checked the scheme document."},
        )
    )

    rows = by_key(ok(client.get("/api/holdings")))
    assert rows[str(LIQUID_CODE)]["class_confirmed"] is True
