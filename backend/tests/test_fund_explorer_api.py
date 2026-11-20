"""The fund explorer over HTTP: filters, sorts and pages of live schemes, and one scheme's
NAVs, TER history and rolling returns with each window's working.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session
from test_fund_metrics import add_scheme

from alphapulse.api import create_app
from alphapulse.funds.metrics import compute_metrics
from alphapulse.models import AmfiTer, AmfiTerLine, AmfiTerLink
from alphapulse.models.enums import SchemePlan, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.settings import Settings
from alphapulse.tax.schemes import classify_schemes

NOW = datetime(2026, 11, 20, 19, 0, tzinfo=UTC)
FLEXI = "Equity Scheme - Flexi Cap Fund"


def add_ter(
    session: Session, store: RawStore, scheme_ids: list[int], months: list[tuple[str, str, str]]
) -> None:
    """A TER line linked to `scheme_ids`, with (month, regular total, direct total) rows."""
    artifact = store.put(
        session,
        source=Source.AMFI,
        name=f"ter-{scheme_ids[0]}",
        content=f"ter {scheme_ids}".encode(),
        content_type=XLSX_MEDIA_TYPE,
        fetched_at=NOW,
    )
    line = AmfiTerLine(
        nsdl_code=f"TEST/{scheme_ids[0]}",
        name=f"Line {scheme_ids[0]}",
        name_key=f"line {scheme_ids[0]}",
        scheme_type="Open Ended",
        category=FLEXI,
    )
    session.add(line)
    session.flush()
    for scheme_id in scheme_ids:
        session.add(
            AmfiTerLink(
                line_id=line.id,
                scheme_id=scheme_id,
                linked_at=NOW,
                master_artifact_id=artifact.id,
            )
        )
    for month, regular, direct in months:
        first = date.fromisoformat(month)
        session.add(
            AmfiTer(
                line_id=line.id,
                month=first,
                ter_date=first.replace(day=19),
                regular_base=Decimal(regular) - Decimal("0.2"),
                regular_total=Decimal(regular),
                direct_base=Decimal(direct) - Decimal("0.1"),
                direct_total=Decimal(direct),
                components=[{"plan": "direct", "label": "Brokerage cost (%)", "value": "0.01"}],
                raw_artifact_id=artifact.id,
            )
        )


@pytest.fixture
def ids(clean_ops: Engine, tmp_path: Path) -> dict[str, int]:
    store = RawStore(tmp_path)
    with Session(clean_ops) as session:
        ids = {
            "slow": add_scheme(session, 101, "0.1"),
            "middle": add_scheme(session, 102, "0.2"),
            "fast": add_scheme(session, 103, "0.5", category="Equity Schemes - Flexi Cap Fund"),
            "regular": add_scheme(session, 104, "0.2", plan=SchemePlan.REGULAR),
            "debt": add_scheme(session, 105, "0.1", category="Debt Scheme - Liquid Fund"),
            "stopped": add_scheme(session, 106, "0.1", last=date(2026, 9, 30)),
        }
        add_ter(
            session,
            store,
            [ids["middle"], ids["regular"]],
            [
                ("2026-10-01", "1.30", "0.70"),
                ("2026-11-01", "1.29", "0.68"),
            ],
        )
        add_ter(session, store, [ids["fast"]], [("2026-11-01", "2.10", "0.40")])
        # A single-plan scheme NAVAll calls direct, filed in AMFI's Regular columns.
        add_ter(session, store, [ids["debt"]], [("2026-11-01", "0.47", "0")])
        classify_schemes(session, now=NOW)
        compute_metrics(session, NOW)
        session.commit()
    return ids


@pytest.fixture
def client(ids: dict[str, int], tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(Settings(raw_data_dir=tmp_path), clock=lambda: NOW)
    with api_client(app) as client:
        yield client


def funds(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/api/funds", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def codes(body: dict[str, Any]) -> list[int]:
    return [fund["amfi_code"] for fund in body["funds"]]


def test_only_live_schemes_are_listed(client: TestClient) -> None:
    body = funds(client)

    assert body["newest_nav_date"] == "2026-11-20"
    assert body["live_from"] == "2026-10-21"
    assert body["total"] == 5
    assert 106 not in codes(body)


def test_the_category_filter_joins_amfis_two_spellings(client: TestClient) -> None:
    body = funds(client)
    flexi = next(item for item in body["categories"] if item["label"] == FLEXI)
    assert flexi == {"key": "equity scheme - flexi cap fund", "label": FLEXI, "count": 4}

    filtered = funds(client, category=flexi["key"])

    assert sorted(codes(filtered)) == [101, 102, 103, 104]


def test_tax_class_and_search_filter(client: TestClient) -> None:
    assert codes(funds(client, tax_class="specified_debt_fund")) == [105]
    assert codes(funds(client, q="103")) == [103]
    assert codes(funds(client, q="scheme 10")) == [101, 102, 103, 104, 105]


def test_sorting_by_ter_puts_schemes_without_one_last(client: TestClient) -> None:
    body = funds(client, sort="ter")

    # 103 direct 0.40, 105 filed as regular 0.47, 102 direct 0.68, 104 regular 1.29, then 101
    # with no TER.
    assert codes(body) == [103, 105, 102, 104, 101]
    first = body["funds"][0]
    assert (first["ter_percent"], first["ter_date"]) == ("0.4", "2026-11-19")


def test_sorting_by_the_3_year_median_and_by_consistency(client: TestClient) -> None:
    by_median = funds(client, sort="median_3y")
    by_consistency = funds(client, sort="consistency")

    assert codes(by_median)[:2] == [103, 102]
    fast = by_median["funds"][0]
    assert fast["median_3y_percent"] == "50"
    assert (fast["beats_3y"], fast["benchmarked_3y"], fast["consistency_3y_percent"]) == (
        58,
        58,
        "100",
    )
    # 103 beats every window; the rest beat none and fall back to the median.
    assert codes(by_consistency)[0] == 103


def test_pages_hold_their_place(client: TestClient) -> None:
    first = funds(client, sort="name", limit=2)
    second = funds(client, sort="name", limit=2, offset=2)

    assert (first["total"], second["total"]) == (5, 5)
    assert codes(first) + codes(second) == [101, 102, 103, 104]


def test_a_scheme_sheet_shows_every_figures_working(client: TestClient) -> None:
    response = client.get("/api/funds/102")

    assert response.status_code == 200
    body = response.json()
    assert body["scheme"]["amfi_code"] == 102
    assert body["category_key"] == "equity scheme - flexi cap fund"
    assert body["tax_class"]["tax_class"] == "equity_oriented_fund"
    assert body["live"] is True
    assert body["navs"][0] == {"nav_date": "2019-01-01", "nav": "100"}
    assert body["ter"]["basis"] == "direct"
    assert [m["ter_percent"] for m in body["ter"]["months"]] == ["0.68", "0.7"]
    assert body["ter"]["months"][0]["components"] == [
        {"plan": "direct", "label": "Brokerage cost (%)", "value_percent": "0.01"}
    ]
    rolling = body["rolling"]
    assert (rolling["as_of"], rolling["lookback_years"], rolling["min_peers"]) == (
        "2026-11-20",
        5,
        3,
    )
    three = next(h for h in rolling["horizons"] if h["years"] == 3)
    assert (three["median_percent"], three["p10_percent"], three["p90_percent"]) == ("20",) * 3
    assert three["peers"] == 3
    assert three["windows"][0] == {
        "month_end": "2022-01-31",
        "start": "2019-01-31",
        "start_nav": "100",
        "end": "2022-01-31",
        "end_nav": "172.8",
        "cagr_percent": "20",
        "category_median_percent": "20",
        "beat": False,
    }
    assert three["point"] == {
        "start": "2023-11-20",
        "start_nav": "207.36",
        "end": "2026-11-20",
        "end_nav": "358.31808",
        "cagr_percent": "20",
    }


def test_a_single_plan_scheme_reads_the_plan_amfi_filed_it_under(client: TestClient) -> None:
    body = client.get("/api/funds/105").json()

    assert body["ter"]["basis"] == "only_plan_filed"
    assert body["ter"]["months"][0]["ter_percent"] == "0.47"


def test_a_stopped_scheme_says_why_it_has_no_rolling_returns(client: TestClient) -> None:
    body = client.get("/api/funds/106").json()

    assert body["live"] is False
    assert body["rolling"] is None
    assert "stopped on 2026-09-30" in body["rolling_reason"]
    assert body["ter"] == {"basis": None, "lines": [], "months": []}


def test_an_unknown_scheme_is_not_found(client: TestClient) -> None:
    assert client.get("/api/funds/999999").status_code == 404
