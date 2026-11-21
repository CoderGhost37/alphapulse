"""The tax profile, the rules list and scheme tax classes, over HTTP."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.models import AuditLog, Scheme
from alphapulse.settings import Settings
from alphapulse.tax.rules import SEEDED_RULES, sync_tax_rules
from alphapulse.tax.schemes import classify_schemes

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SEEDED = {
    "residency": "resident",
    "regime": "new",
    "slab_percent": "25",
    "surcharge_percent": "0",
    "cess_percent": "4",
    "financial_year": 2026,
    "realised_stcg_equity": "0.00",
    "realised_ltcg_equity": "0.00",
    "realised_stcg_slab": "0.00",
    "realised_ltcg_other": "0.00",
    "short_term_loss_carried": "0.00",
    "long_term_loss_carried": "0.00",
}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def audits(engine: Engine, action: str) -> list[AuditLog]:
    with Session(engine) as session:
        return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def profile_fields(body: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in body.items() if key != "updated_at"}


def test_the_profile_starts_with_the_plans_values(client: TestClient) -> None:
    body = client.get("/api/tax/profile").json()

    assert profile_fields(body) == SEEDED


def test_a_profile_change_is_saved_and_audited_and_the_same_values_write_nothing(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    change = SEEDED | {
        "slab_percent": "30",
        "surcharge_percent": "10",
        "realised_stcg_equity": "-1250.50",
        "realised_ltcg_equity": "40000",
        "long_term_loss_carried": "12000.75",
    }

    saved = client.put("/api/tax/profile", json=change)

    assert saved.status_code == 200
    assert profile_fields(saved.json()) == change | {
        "realised_stcg_equity": "-1250.50",
        "realised_ltcg_equity": "40000.00",
    }
    [entry] = audits(clean_ops, "set_tax_profile")
    assert entry.before is not None and entry.before["slab_percent"] == "25.00"
    assert entry.after is not None and entry.after["slab_percent"] == "30"
    assert entry.after["realised_stcg_equity"] == "-1250.50"

    clock.now = NOW + timedelta(hours=1)
    again = client.put("/api/tax/profile", json=change | {"slab_percent": "30.00"})
    assert again.status_code == 200
    assert again.json()["updated_at"] == saved.json()["updated_at"]
    assert len(audits(clean_ops, "set_tax_profile")) == 1


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("slab_percent", "101", "slab_percent must be a percent from 0 to 100"),
        ("cess_percent", "4.125", "cess_percent must be a percent"),
        ("surcharge_percent", "-1", "surcharge_percent must be a percent"),
        ("realised_ltcg_equity", "10.001", "realised_ltcg_equity must be rupees"),
        ("realised_stcg_slab", "1e5", "realised_stcg_slab must be rupees"),
        ("short_term_loss_carried", "-5", "short_term_loss_carried must not be negative"),
        ("financial_year", 1999, "financial_year must be a year from 2000 to 2100"),
    ],
)
def test_an_invalid_profile_is_refused_and_nothing_is_written(
    client: TestClient, clean_ops: Engine, field: str, value: object, reason: str
) -> None:
    refused = client.put("/api/tax/profile", json=SEEDED | {field: value})

    assert refused.status_code == 422
    assert reason in refused.json()["detail"]
    assert profile_fields(client.get("/api/tax/profile").json()) == SEEDED
    assert audits(clean_ops, "set_tax_profile") == []


def test_an_unknown_residency_is_refused(client: TestClient) -> None:
    assert client.put("/api/tax/profile", json=SEEDED | {"residency": "nri"}).status_code == 422


def test_the_rules_list_shows_every_seeded_rule_with_its_source(
    client: TestClient, clean_ops: Engine
) -> None:
    empty = client.get("/api/tax/rules").json()
    assert empty == {"rules": [], "seeded": len(SEEDED_RULES)}
    with Session(clean_ops) as session:
        sync_tax_rules(session, now=NOW)
        session.commit()

    rules = client.get("/api/tax/rules").json()["rules"]

    assert len(rules) == len(SEEDED_RULES)
    stcg = next(rule for rule in rules if rule["code"] == "listed_equity_share.stcg.2024-07-23")
    assert stcg["rate_percent"] == "20"
    assert stcg["rate_kind"] == "percent"
    assert stcg["long_term_after_months"] == 12
    assert stcg["transfer_from"] == "2024-07-23"
    assert stcg["transfer_before"] is None
    assert stcg["section"].startswith("111A of the Income-tax Act, 1961")
    assert stcg["status"] == "verified"
    assert stcg["verified_on"] == "2026-11-20"
    assert stcg["sources"][0]["url"].startswith("https://www.pib.gov.in/")
    ltcg = next(rule for rule in rules if rule["code"] == "listed_equity_share.ltcg.2024-07-23")
    assert (ltcg["rate_percent"], ltcg["exemption"]) == ("12.5", "125000.00")
    review = [rule for rule in rules if rule["status"] == "needs_review"]
    assert review and all(rule["review_reason"] for rule in review)


def test_the_recheck_job_is_in_the_jobs_list(client: TestClient) -> None:
    jobs = {job["name"]: job for job in client.get("/api/jobs").json()}

    assert jobs["tax_rules_recheck"]["schedule"] == "0 9 1 4 *"


def add_schemes(engine: Engine, categories: dict[int, str | None]) -> None:
    with Session(engine) as session:
        for code, category in categories.items():
            session.add(Scheme(amfi_code=code, name=f"Scheme {code}", amc="AMC", category=category))
        session.flush()
        classify_schemes(session, now=NOW)
        session.add(Scheme(amfi_code=999, name="Not yet classified", amc="AMC"))
        session.commit()


@pytest.fixture
def schemes(clean_ops: Engine) -> None:
    add_schemes(
        clean_ops,
        {
            101: "Equity Scheme - Large Cap Fund",
            102: "Equity Scheme - ELSS",
            103: "Debt Scheme - Liquid Fund",
            104: "Hybrid Scheme - Aggressive Hybrid Fund",
            105: "Other Scheme - FoF Domestic",
            106: "Exchange Traded Funds (ETFs) - Gold ETF",
        },
    )


def counts(body: dict[str, Any]) -> dict[str, int]:
    return {row["tax_class"]: row["count"] for row in body["counts"]}


@pytest.mark.usefixtures("schemes")
def test_schemes_are_listed_by_class_with_counts(client: TestClient) -> None:
    body = client.get("/api/tax/schemes").json()

    assert counts(body) == {
        "equity_oriented_fund": 2,
        "specified_debt_fund": 1,
        "other_fund_listed": 0,
        "other_fund_unlisted": 0,
        "gold_silver_etf": 1,
        "needs_review": 2,
    }
    assert body["unclassified"] == 1
    assert [scheme["amfi_code"] for scheme in body["schemes"]] == [101, 102, 103, 104, 105, 106]
    elss = body["schemes"][1]
    assert (elss["basis"], elss["tax_class"], elss["lock_in_months"]) == (
        "Equity Scheme - ELSS",
        "equity_oriented_fund",
        36,
    )
    review = client.get("/api/tax/schemes", params={"class": "needs_review"}).json()
    assert [scheme["amfi_code"] for scheme in review["schemes"]] == [104, 105]
    page = client.get("/api/tax/schemes", params={"limit": 2}).json()
    assert [scheme["amfi_code"] for scheme in page["schemes"]] == [101, 102]
    assert page["next_after"] == 102
    rest = client.get("/api/tax/schemes", params={"limit": 2, "after": 102}).json()
    assert [scheme["amfi_code"] for scheme in rest["schemes"]] == [103, 104]


@pytest.mark.usefixtures("schemes")
def test_an_override_with_a_reason_sets_the_class_and_is_audited(
    client: TestClient, clean_ops: Engine
) -> None:
    body = {"tax_class": "other_fund_unlisted", "reason": "A gold fund of funds."}

    saved = client.put("/api/tax/schemes/105/class", json=body)

    assert saved.status_code == 200
    scheme = saved.json()
    assert (scheme["tax_class"], scheme["derived_class"], scheme["override_reason"]) == (
        "other_fund_unlisted",
        "needs_review",
        "A gold fund of funds.",
    )
    assert client.put("/api/tax/schemes/105/class", json=body).status_code == 200
    [entry] = audits(clean_ops, "set_scheme_tax_class")
    assert entry.entity_id == "105"
    assert entry.after is not None and entry.after["override_class"] == "other_fund_unlisted"
    listing = client.get("/api/tax/schemes", params={"class": "other_fund_unlisted"}).json()
    assert [row["amfi_code"] for row in listing["schemes"]] == [105]
    assert counts(listing)["needs_review"] == 1
    assert (
        client.get("/api/tax/schemes", params={"overridden": True}).json()["schemes"][0][
            "amfi_code"
        ]
        == 105
    )

    cleared = client.delete("/api/tax/schemes/105/class")

    assert cleared.status_code == 200
    assert cleared.json()["tax_class"] == "needs_review"
    assert cleared.json()["override_class"] is None
    assert len(audits(clean_ops, "clear_scheme_tax_class")) == 1


@pytest.mark.usefixtures("schemes")
@pytest.mark.parametrize(
    ("code", "body", "status"),
    [
        (105, {"tax_class": "needs_review", "reason": "x"}, 422),
        (105, {"tax_class": "gold_silver_etf", "reason": "  "}, 422),
        (105, {"tax_class": "gold_silver_etf", "reason": "x" * 501}, 422),
        (404404, {"tax_class": "gold_silver_etf", "reason": "x"}, 404),
        (999, {"tax_class": "gold_silver_etf", "reason": "x"}, 409),
    ],
)
def test_a_bad_override_is_refused_and_nothing_is_written(
    client: TestClient, clean_ops: Engine, code: int, body: dict[str, str], status: int
) -> None:
    assert client.put(f"/api/tax/schemes/{code}/class", json=body).status_code == status
    assert audits(clean_ops, "set_scheme_tax_class") == []
