from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from api_client import api_client
from company_seed import (
    NET_PROFIT,
    NOW,
    Y0,
    Y1,
    Lines,
    add_lines,
    add_members,
    artifact,
)
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.companies import sets
from alphapulse.companies.metrics import EQUITY, OPERATING_PROFIT, REVENUE, TOTAL_LIABILITY
from alphapulse.companies.scores import CompanyScore, Score, sector_companies
from alphapulse.models.enums import FactorRunStatus
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

# Operating margin weighs 2 and liabilities to equity 1. Nobody has equity for Y-1, so ROE has
# no values and no Z, and leaves no company partial.
IT_SET = """
metrics:
  - {id: operating_margin, weight: 2, min_years: 1, source: test}
  - {id: liabilities_to_equity, weight: 1, min_years: 1, source: test}
  - {id: roe, weight: 1, min_years: 2, source: test}
  - {id: ebit_margin, tier: B, label: EBIT margin, weight: 2, min_years: 1, source: test}
"""
DEFAULT_SET = "metrics:\n  - {id: roe, weight: 1, min_years: 2, source: test}\n"


def books(margin: str | None, liabilities: str) -> Lines:
    """Revenue of 100 and equity of 100, so margin is operating profit in percent and the
    liabilities are liabilities to equity times 100.
    """
    lines: Lines = {
        REVENUE: {Y1: "100", Y0: "100"},
        NET_PROFIT: {Y1: "10", Y0: "10"},
        EQUITY: {Y0: "100"},
        TOTAL_LIABILITY: {Y0: liabilities},
    }
    return lines if margin is None else {**lines, OPERATING_PROFIT: {Y0: margin}}


# Margins 10 to 50 have median 30 and MAD 10, so a Z of ±1.3490 at 10 points from it and
# ±0.6745 at 5. Liabilities to equity 1 to 5 and 3 again have median 3 and MAD 1, lower better,
# so S1 (1.0) gets +1.3490. S6 has no operating profit.
SIX = [
    books("10", "100"),
    books("20", "200"),
    books("30", "300"),
    books("40", "400"),
    books("50", "500"),
    books(None, "300"),
]


@pytest.fixture(autouse=True)
def metric_sets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = tmp_path / "sets"
    directory.mkdir()
    (directory / "it.yaml").write_text(IT_SET, encoding="utf-8")
    (directory / "default.yaml").write_text(DEFAULT_SET, encoding="utf-8")
    loaded = sets.load_sets(directory)
    monkeypatch.setattr(sets, "shipped", lambda: loaded)


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def seed(
    session: Session,
    store: RawStore,
    companies: Sequence[Lines],
    known_from: datetime = NOW - timedelta(days=1),
) -> None:
    # A capital goods member with the same books is never compared with the IT companies.
    ids = add_members(session, store, ["it"] * len(companies) + ["capital_goods"])
    raw = artifact(session, store)
    for instrument_id, lines in zip(ids, [*companies, companies[0]], strict=True):
        add_lines(session, raw, instrument_id, lines, known_from=known_from)


def by_symbol(companies: Sequence[CompanyScore]) -> dict[str | None, CompanyScore]:
    return {company.symbol: company for company in companies}


def test_companies_are_scored_within_their_sector(session: Session, store: RawStore) -> None:
    seed(session, store, SIX)

    found = sector_companies(session, "it", NOW)

    assert [(c.symbol, c.rank, c.composite) for c in found.companies] == [
        ("S5", 1, Decimal("0.4496")),
        ("S4", 2, Decimal("0.2249")),
        ("S3", 3, Decimal("0.0000")),
        ("S6", 4, Decimal("0.0000")),
        ("S2", 5, Decimal("-0.2249")),
        ("S1", 6, Decimal("-0.4496")),
    ]
    assert by_symbol(found.companies)["S1"].scores["operating_margin"] == Score(
        Decimal("10.0000"), Decimal("-1.3490"), None
    )


def test_a_lower_is_better_metric_has_its_z_flipped(session: Session, store: RawStore) -> None:
    seed(session, store, SIX)

    companies = by_symbol(sector_companies(session, "it", NOW).companies)

    assert companies["S1"].scores["liabilities_to_equity"] == Score(
        Decimal("1.0000"), Decimal("1.3490"), None
    )
    assert companies["S5"].scores["liabilities_to_equity"].z == Decimal("-1.3490")


def test_a_company_missing_a_metric_others_have_is_partial(
    session: Session, store: RawStore
) -> None:
    seed(session, store, SIX)

    companies = by_symbol(sector_companies(session, "it", NOW).companies)

    s6, s5 = companies["S6"], companies["S5"]
    assert (s6.partial, s6.metrics_used) == (True, 1)
    assert s6.scores["operating_margin"] == Score(None, None, "no operating profit for Mar 2026")
    assert (s5.partial, s5.metrics_used) == (False, 2)


def test_a_metric_with_fewer_than_5_values_has_no_z(session: Session, store: RawStore) -> None:
    seed(session, store, SIX[:4])

    found = sector_companies(session, "it", NOW)

    spreads = {spread.entry.id: spread for spread in found.metrics}
    assert spreads["operating_margin"].with_value == 4
    assert spreads["operating_margin"].spread is not None
    assert spreads["operating_margin"].spread.status == FactorRunStatus.TOO_FEW
    s1 = by_symbol(found.companies)["S1"]
    assert s1.scores["operating_margin"] == Score(
        Decimal("10.0000"), None, "4 companies have a value, and a Z needs 5"
    )
    assert (s1.composite, s1.rank, s1.partial) == (None, None, False)


def test_a_tier_b_kpi_is_listed_without_values(session: Session, store: RawStore) -> None:
    seed(session, store, SIX)

    found = sector_companies(session, "it", NOW)

    (tier_b,) = [spread for spread in found.metrics if spread.entry.metric is None]
    assert (tier_b.entry.id, tier_b.with_value, tier_b.spread) == ("ebit_margin", 0, None)
    assert all("ebit_margin" not in company.scores for company in found.companies)


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"), SIX)
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def test_the_api_sends_the_set_and_each_company(client: TestClient) -> None:
    response = client.get("/api/sectors/it/companies")

    assert response.status_code == 200
    body = response.json()
    assert (body["sector_name"], body["set_file"]) == ("Information technology", "it.yaml")
    assert body["as_of"] == "2026-11-20T10:00:00+05:30"
    margin, *_, tier_b = body["metrics"]
    assert margin == {
        "id": "operating_margin",
        "label": "Operating margin",
        "tier": "A",
        "weight": "2",
        "min_years": 1,
        "source": "test",
        "unit": "percent",
        "direction": "higher",
        "formula": margin["formula"],
        "stand_in": margin["stand_in"],
        "not_available": None,
        "with_value": 5,
        "z_status": "scored",
        "center": "30.000000000000",
        "scale": "14.826000000000",
    }
    assert margin["stand_in"].startswith("EBITDA margin")
    assert (tier_b["id"], tier_b["unit"], tier_b["not_available"]) == (
        "ebit_margin",
        None,
        "not available yet: needs document extraction",
    )
    first = body["companies"][0]
    keys = ("isin", "symbol", "name", "composite", "partial", "rank")
    assert {key: first[key] for key in keys} == {
        "isin": "INE000000050",
        "symbol": "S5",
        "name": "Company 5",
        "composite": "0.4496",
        "partial": False,
        "rank": 1,
    }
    assert first["metrics"]["liabilities_to_equity"] == {
        "raw": "5.0000",
        "z": "-1.3490",
        "reason": None,
        "note": None,
    }


def test_the_api_reads_what_was_known_at_as_of(client: TestClient) -> None:
    before = datetime(2026, 11, 1, tzinfo=UTC).isoformat()

    body = client.get("/api/sectors/it/companies", params={"as_of": before}).json()

    assert len(body["companies"]) == 6
    assert all(company["composite"] is None for company in body["companies"])
    assert body["companies"][0]["metrics"]["operating_margin"]["reason"] == (
        "no two consecutive years with revenue and net profit"
    )


def test_an_unknown_sector_is_not_found(client: TestClient) -> None:
    assert client.get("/api/sectors/cement/companies").status_code == 404
