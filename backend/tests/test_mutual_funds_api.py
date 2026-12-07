"""The Mutual funds routes over HTTP: shortlists from stored NAVs and TERs, his goals, and a
verdict on each fund he holds in a folio with the tax and exit load of acting on it.
"""

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.funds.advice import read as advice_read
from alphapulse.funds.advice.read import NO_LOAD, month_ends
from alphapulse.ledger import transactions as ledger
from alphapulse.ledger.transactions import Entry, SchemeRef
from alphapulse.models import (
    AmfiTer,
    AmfiTerFile,
    AmfiTerLine,
    AmfiTerLink,
    CasImport,
    FundGoal,
    JobRun,
    NavSnapshot,
    Scheme,
    SchemeTaxClassification,
    Transaction,
)
from alphapulse.models.enums import (
    ExitLoadUnit,
    JobStatus,
    JobTrigger,
    SchemePlan,
    SchemeTaxClass,
    Source,
    TransactionType,
)
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.settings import Settings
from alphapulse.tax.exit_loads import Schedule, Tier, set_schedule
from alphapulse.tax.rules import sync_tax_rules

D = Decimal
NOW = datetime(2026, 12, 7, 18, 0, tzinfo=IST)
AS_OF = date(2026, 11, 30)
TER_MONTH = date(2026, 11, 1)
LATEST = date(2026, 12, 4)

INDEX = "Index Funds - Equity Funds"
LIQUID = "Debt Scheme - Liquid Fund"
FLEXI = "Equity Scheme - Flexi Cap Fund"
SECTORAL = "Equity Scheme - Sectoral/ Thematic"
ARBITRAGE = "Hybrid Scheme - Arbitrage Fund"
ELSS = "Equity Scheme - ELSS"
BAF = "Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage"

EQUITY = SchemeTaxClass.EQUITY_ORIENTED_FUND

# Held schemes.
FLEXI_REGULAR, FLEXI_DIRECT = 3001, 3002
DEAR_NIFTY = 3011
SECTOR = 3021
BAF_REGULAR, BAF_DIRECT = 3031, 3032
HELD_LIQUID = 3041
DEAR_N100 = 3012
TAX_SAVER = 3071
IDCW_REGULAR, IDCW_DIRECT, IDCW_GROWTH_DIRECT = 3081, 3082, 3083
GROWTH_REGULAR_NO_TWIN, PAYOUT_ONLY_DIRECT = 3091, 3092
# Not held.
CHEAP_NIFTY, EQUAL_WEIGHT, ARB_OPEN, ARB_EQUITY = 3051, 3052, 3061, 3062
CHEAP_N100 = 3053


def add_scheme(
    session: Session,
    code: int,
    name: str,
    category: str,
    tax_class: SchemeTaxClass,
    *,
    rate: str = "0.008",
    plan: SchemePlan = SchemePlan.DIRECT,
    months: int = 60,
    option: str = "Growth",
    lock_in_months: int | None = None,
) -> Scheme:
    """A plan with a NAV at each of the last `months` + 1 month ends and one in December."""
    row = Scheme(
        amfi_code=code, name=name, plan=plan, option=option, amc="Test AMC", category=category
    )
    session.add(row)
    session.flush()
    session.add(
        SchemeTaxClassification(
            scheme_id=row.id,
            derived_class=tax_class,
            basis=category,
            derived_reason="Seeded for a test.",
            lock_in_months=lock_in_months,
            classified_at=NOW,
        )
    )
    step = 1 + D(rate)
    navs = [D(10)]
    for _ in range(months):
        navs.append(navs[-1] * step)
    ends = month_ends(AS_OF, months)
    rows = [
        {"scheme_id": row.id, "nav_date": day, "nav": nav.quantize(D("0.0001"))}
        for day, nav in zip(ends, navs, strict=True)
    ]
    rows.append({"scheme_id": row.id, "nav_date": LATEST, "nav": rows[-1]["nav"]})
    session.execute(insert(NavSnapshot), rows)
    return row


def add_ter(
    session: Session, store: RawStore, schemes: list[Scheme], regular: str, direct: str
) -> None:
    artifact = store.put(
        session,
        source=Source.AMFI,
        name=f"ter-{schemes[0].amfi_code}",
        content=f"ter {schemes[0].amfi_code}".encode(),
        content_type=XLSX_MEDIA_TYPE,
        fetched_at=NOW,
    )
    line = AmfiTerLine(
        nsdl_code=f"TEST/{schemes[0].amfi_code}",
        name=schemes[0].name,
        name_key=schemes[0].name.casefold(),
        scheme_type="Open Ended",
        category=schemes[0].category or "",
    )
    session.add(line)
    session.flush()
    for scheme in schemes:
        session.add(
            AmfiTerLink(
                line_id=line.id,
                scheme_id=scheme.id,
                linked_at=NOW,
                master_artifact_id=artifact.id,
            )
        )
    session.add(
        AmfiTer(
            line_id=line.id,
            month=TER_MONTH,
            ter_date=TER_MONTH,
            regular_base=D(regular),
            regular_total=D(regular),
            direct_base=D(direct),
            direct_total=D(direct),
            components=[],
            raw_artifact_id=artifact.id,
        )
    )


def ter_file(session: Session, store: RawStore) -> None:
    at = datetime(2026, 12, 2, 9, 0, tzinfo=IST)
    run = JobRun(
        job_name="amfi_ter",
        trigger=JobTrigger.MANUAL,
        requested_at=at,
        started_at=at,
        finished_at=at,
        status=JobStatus.SUCCEEDED,
    )
    session.add(run)
    artifact = store.put(
        session,
        source=Source.AMFI,
        name="ter-file",
        content=b"ter file",
        content_type=XLSX_MEDIA_TYPE,
        fetched_at=at,
    )
    session.flush()
    session.add(
        AmfiTerFile(
            job_run_id=run.id,
            month=TER_MONTH,
            fetched_at=at,
            raw_artifact_id=artifact.id,
            master_artifact_id=artifact.id,
            complete=True,
            data_rows=0,
            last_ter_date=TER_MONTH,
            lines=0,
            matched_lines=0,
            unmatched_lines=0,
            problems={},
            changes={},
            unmatched=[],
        )
    )


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    store = RawStore(tmp_path)
    with Session(clean_ops) as session, session.begin():
        ter_file(session, store)
        flexi_reg = add_scheme(
            session, FLEXI_REGULAR, "Some Flexi Cap Fund", FLEXI, EQUITY, plan=SchemePlan.REGULAR
        )
        flexi_dir = add_scheme(session, FLEXI_DIRECT, "Some Flexi Cap Fund", FLEXI, EQUITY)
        add_ter(session, store, [flexi_reg, flexi_dir], "1.60", "0.60")
        cheap = add_scheme(session, CHEAP_NIFTY, "Cheap Nifty 50 Index Fund", INDEX, EQUITY)
        add_ter(session, store, [cheap], "0.10", "0.10")
        dear = add_scheme(
            session, DEAR_NIFTY, "Dear Nifty 50 Index Fund", INDEX, EQUITY, rate="0.0085"
        )
        add_ter(session, store, [dear], "0.35", "0.35")
        cheap_100 = add_scheme(session, CHEAP_N100, "Cheap Nifty 100 Index Fund", INDEX, EQUITY)
        add_ter(session, store, [cheap_100], "0.10", "0.10")
        dear_100 = add_scheme(session, DEAR_N100, "Dear Nifty 100 Index Fund", INDEX, EQUITY)
        add_ter(session, store, [dear_100], "0.40", "0.40")
        tax_saver = add_scheme(
            session, TAX_SAVER, "Some Tax Saver Fund", ELSS, EQUITY, lock_in_months=36
        )
        add_ter(session, store, [tax_saver], "0.70", "0.70")
        # A payout plan whose AMFI TER line also links its direct payout and growth plans.
        idcw_plans = [
            add_scheme(
                session, code, "Payout Flexi Cap Fund", FLEXI, EQUITY, plan=plan, option=option
            )
            for code, plan, option in (
                (IDCW_REGULAR, SchemePlan.REGULAR, "IDCW"),
                (IDCW_DIRECT, SchemePlan.DIRECT, "IDCW"),
                (IDCW_GROWTH_DIRECT, SchemePlan.DIRECT, "Growth"),
            )
        ]
        add_ter(session, store, idcw_plans, "1.50", "0.50")
        # A growth plan whose only direct plan on the line pays out.
        lone = [
            add_scheme(
                session, code, "Lone Flexi Cap Fund", FLEXI, EQUITY, plan=plan, option=option
            )
            for code, plan, option in (
                (GROWTH_REGULAR_NO_TWIN, SchemePlan.REGULAR, "Growth"),
                (PAYOUT_ONLY_DIRECT, SchemePlan.DIRECT, "IDCW"),
            )
        ]
        add_ter(session, store, lone, "1.50", "0.50")
        equal = add_scheme(session, EQUAL_WEIGHT, "Nifty 50 Equal Weight Index Fund", INDEX, EQUITY)
        add_ter(session, store, [equal], "0.05", "0.05")
        sector = add_scheme(session, SECTOR, "Banking Opportunities Fund", SECTORAL, EQUITY)
        add_ter(session, store, [sector], "0.80", "0.80")
        baf_reg = add_scheme(
            session,
            BAF_REGULAR,
            "Some Balanced Advantage Fund",
            BAF,
            SchemeTaxClass.NEEDS_REVIEW,
            plan=SchemePlan.REGULAR,
        )
        baf_dir = add_scheme(
            session, BAF_DIRECT, "Some Balanced Advantage Fund", BAF, SchemeTaxClass.NEEDS_REVIEW
        )
        add_ter(session, store, [baf_reg, baf_dir], "1.90", "0.70")
        for i, (rate, ter) in enumerate(
            [("0.0050", "0.10"), ("0.0052", "0.12"), ("0.0060", "0.40")]
        ):
            liquid = add_scheme(
                session,
                HELD_LIQUID + i,
                f"Liquid Fund {i}",
                LIQUID,
                SchemeTaxClass.SPECIFIED_DEBT_FUND,
                rate=rate,
            )
            add_ter(session, store, [liquid], ter, ter)
        young = add_scheme(
            session,
            3049,
            "Young Liquid Fund",
            LIQUID,
            SchemeTaxClass.SPECIFIED_DEBT_FUND,
            months=20,
        )
        add_ter(session, store, [young], "0.20", "0.20")
        arb_open = add_scheme(
            session, ARB_OPEN, "Open Arbitrage Fund", ARBITRAGE, SchemeTaxClass.NEEDS_REVIEW
        )
        arb_equity = add_scheme(session, ARB_EQUITY, "Equity Arbitrage Fund", ARBITRAGE, EQUITY)
        add_ter(session, store, [arb_open], "0.30", "0.30")
        add_ter(session, store, [arb_equity], "0.30", "0.30")
        sync_tax_rules(session, now=NOW)
    app = create_app(Settings(raw_data_dir=tmp_path), clock=FakeClock(NOW, step=timedelta(0)))
    with api_client(app) as client:
        yield client


def ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def folio(client: TestClient, number: str = "1234567/89") -> int:
    body = {"kind": "folio", "institution": "Test AMC", "number": number}
    return int(ok(client.post("/api/accounts", json=body))["id"])


def buy(
    client: TestClient, account_id: int, code: int, on: str, price: str, quantity: str = "100"
) -> None:
    body = {
        "account_id": account_id,
        "amfi_code": code,
        "type": "buy",
        "trade_date": on,
        "quantity": quantity,
        "price": price,
        "fees": "0",
        "stt_paid": False,
    }
    ok(client.post("/api/transactions", json=body))


def role(body: dict[str, Any], bucket: str, key: str) -> dict[str, Any]:
    for found in body["buckets"]:
        if found["bucket"] == bucket:
            for part in found["parts"]:
                for item in part["roles"]:
                    if item["key"] == key:
                        return dict(item)
    raise AssertionError(f"No role {key} in {bucket}.")


def test_shortlists_are_worked_out_from_stored_navs_and_ters(client: TestClient) -> None:
    body = ok(client.get("/api/mutual-funds/shortlists"))

    assert (body["as_of"], body["ter_month"]) == ("2026-11-30", "2026-11-01")
    assert [b["bucket"] for b in body["buckets"]] == ["emergency", "short", "medium", "long"]

    liquid = role(body, "emergency", "liquid")
    assert [f["amfi_code"] for f in liquid["funds"]] == [HELD_LIQUID + 1, HELD_LIQUID]
    assert liquid["median_ter_pct"] == "0.16"
    assert liquid["left_out"] == [
        {"why": "short_history", "count": 1, "withheld": True},
        {"why": "ter_above_median", "count": 1, "withheld": False},
    ]
    first = liquid["funds"][0]
    assert first["ter_pct"] == "0.12"
    assert first["category_label"] == "Liquid"
    assert first["whole_months"] == 60
    assert first["return_1y_pct"] is not None and first["cagr_5y_pct"] is not None

    nifty = role(body, "long", "nifty_50")
    assert [f["name"] for f in nifty["funds"]] == [
        "Cheap Nifty 50 Index Fund",
        "Dear Nifty 50 Index Fund",
    ]
    assert nifty["ranking"] == "index_cost"

    arbitrage = role(body, "short", "arbitrage")
    assert [f["amfi_code"] for f in arbitrage["funds"]] == [ARB_EQUITY]
    assert [f["amfi_code"] for f in arbitrage["awaiting_tax_class"]] == [ARB_OPEN]
    # Regular and payout plans are never candidates.
    flexi = role(body, "long", "flexi_cap")
    assert flexi["candidates"] == 2 and flexi["optional"]
    assert [f["amfi_code"] for f in flexi["funds"]] == [IDCW_GROWTH_DIRECT]
    assert flexi["left_out"] == [{"why": "ter_above_median", "count": 1, "withheld": False}]

    long_goal = next(b for b in body["buckets"] if b["bucket"] == "long")
    assert (long_goal["horizon_from"], long_goal["horizon_below"], long_goal["horizon_most"]) == (
        "7",
        None,
        "60",
    )


def held(body: dict[str, Any], code: int) -> dict[str, Any]:
    return next(dict(h) for h in body["holdings"] if h["fund"]["amfi_code"] == code)


def test_each_held_fund_gets_a_verdict_its_reason_and_the_cost_of_acting(
    client: TestClient,
) -> None:
    account_id = folio(client)
    buy(client, account_id, FLEXI_REGULAR, "2025-01-10", "14")
    buy(client, account_id, DEAR_NIFTY, "2025-01-10", "14")
    buy(client, account_id, SECTOR, "2026-09-15", "15")
    buy(client, account_id, BAF_REGULAR, "2025-01-10", "14")
    buy(client, account_id, HELD_LIQUID, "2025-01-10", "13")

    body = ok(client.get("/api/mutual-funds/advice"))

    assert (body["today"], body["as_of"]) == ("2026-12-07", "2026-11-30")
    assert len(body["holdings"]) == 5

    flexi = held(body, FLEXI_REGULAR)
    assert (flexi["verdict"], flexi["reason"]) == ("switch_to_direct", "regular_plan")
    assert flexi["peer"]["amfi_code"] == FLEXI_DIRECT
    assert flexi["ter_gap_pct"] == "1"
    assert (flexi["bucket"], flexi["bucket_assumed"], flexi["years_left"]) == ("long", True, "10")
    assert flexi["now"]["on"] == "2026-12-07"
    assert (flexi["now"]["units"], flexi["now"]["locked_units"]) == ("100", "0")
    # A long-term equity gain inside the year's allowance adds no tax, so the switch is now.
    assert flexi["now"]["tax"] == "0.00"
    # No exit load is entered: the load is unknown, and the tax figure stays.
    assert flexi["now"]["load"] is None and flexi["now"]["load_gap"] == NO_LOAD
    assert flexi["when"]["kind"] == "now"

    dear = held(body, DEAR_NIFTY)
    assert (dear["verdict"], dear["reason"]) == ("replace_cheaper", "index_dearer")
    assert dear["peer"]["amfi_code"] == CHEAP_NIFTY
    assert (dear["ter_gap_pct"], dear["peer_ter_pct"]) == ("0.25", "0.1")

    sector = held(body, SECTOR)
    assert (sector["verdict"], sector["reason"]) == ("exit_misfit", "sectoral_thematic")
    # Its one lot is a short-term gain, and the preview of that day costs less: it waits.
    assert sector["when"]["kind"] == "after"
    assert sector["when"]["on"] == "2027-09-16"
    assert sector["when"]["wait_for"] == ["long_term"]
    assert sector["now"]["tax"] not in (None, "0.00")
    [later] = sector["legs"]
    assert (later["on"], later["units"]) == ("2027-09-16", "100")
    assert D(later["tax"]) < D(sector["now"]["tax"])
    assert D(sector["when"]["saving"]) == D(sector["now"]["tax"]) - D(later["tax"])

    # The sales are listed in verdict order: exits, replacements, switches, then the rest.
    order = [h["verdict"] for h in body["holdings"]]
    assert order == sorted(
        order,
        key=[
            "exit_misfit",
            "replace_cheaper",
            "switch_to_direct",
            "consolidate",
            "keep",
            "withheld",
        ].index,
    )

    # A hybrid whose tax class is not settled: the switch stands, the tax figure is withheld.
    baf = held(body, BAF_REGULAR)
    assert (baf["verdict"], baf["also"]) == ("switch_to_direct", ["not_judged"])
    assert baf["now"]["tax"] is None and baf["now"]["tax_gap"]
    assert baf["when"]["kind"] == "tax_unknown"

    liquid = held(body, HELD_LIQUID)
    assert (liquid["verdict"], liquid["reason"]) == ("withheld", "few_peers")
    assert (liquid["bucket"], liquid["years_left"]) == ("emergency", None)
    assert liquid["now"] is None


def test_a_goal_and_a_bucket_change_the_verdict(client: TestClient) -> None:
    account_id = folio(client)
    buy(client, account_id, FLEXI_DIRECT, "2025-01-10", "14")

    first = held(ok(client.get("/api/mutual-funds/advice")), FLEXI_DIRECT)
    assert (first["verdict"], first["reason"]) == ("keep", "active_equity")

    response = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{FLEXI_DIRECT}/bucket", json={"bucket": "short"}
    )
    assert response.status_code == 204, response.text
    moved = held(ok(client.get("/api/mutual-funds/advice")), FLEXI_DIRECT)
    assert (moved["bucket"], moved["bucket_assumed"]) == ("short", False)
    assert (moved["verdict"], moved["reason"]) == ("exit_misfit", "equity_too_soon")

    goal = ok(client.put("/api/mutual-funds/goals/short", json={"horizon_years": "2.5"}))
    assert (goal["horizon_years"], goal["horizon_assumed"]) == ("2.5", False)
    assert (goal["horizon_set_on"], goal["years_left"]) == ("2026-12-07", "2.5")
    assert held(ok(client.get("/api/mutual-funds/advice")), FLEXI_DIRECT)["years_left"] == "2.5"

    back = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{FLEXI_DIRECT}/bucket", json={"bucket": None}
    )
    assert back.status_code == 204
    again = held(ok(client.get("/api/mutual-funds/advice")), FLEXI_DIRECT)
    assert (again["bucket"], again["bucket_assumed"]) == ("long", True)


def test_a_bucket_needs_a_held_scheme(client: TestClient) -> None:
    account_id = folio(client)
    response = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{CHEAP_NIFTY}/bucket", json={"bucket": "long"}
    )
    assert response.status_code == 404


def test_goals_default_and_refuse_what_does_not_fit(client: TestClient) -> None:
    goals = {g["bucket"]: g for g in ok(client.get("/api/mutual-funds/advice"))["goals"]}
    assert goals["emergency"]["horizon_years"] is None
    assert (goals["medium"]["horizon_years"], goals["medium"]["horizon_assumed"]) == ("5", True)
    assert (goals["medium"]["equity_band_low_pct"], goals["medium"]["equity_band_high_pct"]) == (
        "50",
        "60",
    )
    assert "equity_share_pct" not in goals["medium"]

    for bucket, body in [
        ("short", {"horizon_years": "4"}),
        ("emergency", {"horizon_years": "1"}),
        ("long", {"horizon_years": "10.25"}),
        ("long", {"horizon_years": "60.5"}),
        ("long", {"amount": "0"}),
        ("long", {"amount": "100000000000000"}),
        ("medium", {"equity_share_pct": "35"}),
        ("medium", {"horizon_years": "five"}),
    ]:
        response = client.put(f"/api/mutual-funds/goals/{bucket}", json=body)
        assert response.status_code == 422, (bucket, body, response.text)

    assert (
        ok(client.put("/api/mutual-funds/goals/long", json={"horizon_years": "60"}))[
            "horizon_years"
        ]
        == "60"
    )
    set_ = ok(
        client.put(
            "/api/mutual-funds/goals/medium",
            json={"horizon_years": "4", "amount": "99999999999999.99"},
        )
    )
    assert (set_["horizon_years"], set_["amount"]) == ("4", "99999999999999.99")
    assert (set_["equity_band_low_pct"], set_["equity_band_high_pct"]) == ("30", "40")

    cleared = ok(client.put("/api/mutual-funds/goals/medium", json={}))
    assert (cleared["horizon_years"], cleared["horizon_assumed"]) == ("5", True)
    assert cleared["horizon_set_on"] is None


def test_years_left_count_down_until_equity_no_longer_fits(
    client: TestClient, clean_ops: Engine
) -> None:
    account_id = folio(client)
    buy(client, account_id, FLEXI_DIRECT, "2025-01-10", "14")
    put = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{FLEXI_DIRECT}/bucket", json={"bucket": "medium"}
    )
    assert put.status_code == 204
    ok(client.put("/api/mutual-funds/goals/medium", json={"horizon_years": "4"}))
    assert held(ok(client.get("/api/mutual-funds/advice")), FLEXI_DIRECT)["verdict"] == "keep"

    # Set a year and a half ago: 2.4997 years are left, too few for equity, shown rounded down.
    with Session(clean_ops) as session, session.begin():
        session.execute(update(FundGoal).values(horizon_set_on=date(2025, 6, 7)))
    body = ok(client.get("/api/mutual-funds/advice"))
    medium = next(g for g in body["goals"] if g["bucket"] == "medium")
    assert (medium["horizon_years"], medium["years_left"]) == ("4", "2.4")
    assert medium["equity_band_low_pct"] is None
    flexi = held(body, FLEXI_DIRECT)
    assert (flexi["years_left"], flexi["verdict"], flexi["reason"]) == (
        "2.4",
        "exit_misfit",
        "equity_too_soon",
    )


def test_equity_is_a_misfit_with_fewer_than_three_years_left_before_rounding(
    client: TestClient, clean_ops: Engine
) -> None:
    account_id = folio(client)
    buy(client, account_id, FLEXI_DIRECT, "2025-01-10", "14")
    put = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{FLEXI_DIRECT}/bucket", json={"bucket": "medium"}
    )
    assert put.status_code == 204
    ok(client.put("/api/mutual-funds/goals/medium", json={"horizon_years": "3"}))
    # Set ten days ago: about 2.97 years are left, under three.
    with Session(clean_ops) as session, session.begin():
        session.execute(update(FundGoal).values(horizon_set_on=date(2026, 11, 27)))

    body = ok(client.get("/api/mutual-funds/advice"))

    medium = next(g for g in body["goals"] if g["bucket"] == "medium")
    assert (medium["years_left"], medium["equity_band_low_pct"]) == ("2.9", None)
    flexi = held(body, FLEXI_DIRECT)
    assert (flexi["years_left"], flexi["verdict"], flexi["reason"]) == (
        "2.9",
        "exit_misfit",
        "equity_too_soon",
    )
    assert flexi["figures"]["years_left"] == "2.9"


def test_three_sales_share_each_years_allowance_and_a_split_counts_both_parts(
    client: TestClient,
) -> None:
    account_id = folio(client)
    # About 1,04,000, 85,000 and 1,04,000 of long-term gain against a 1,25,000 allowance.
    buy(client, account_id, DEAR_NIFTY, "2024-06-10", "14", quantity="40000")
    buy(client, account_id, DEAR_N100, "2024-06-10", "14", quantity="40000")
    buy(client, folio(client, "999"), DEAR_NIFTY, "2024-06-10", "14", quantity="40000")

    body = ok(client.get("/api/mutual-funds/advice"))
    first, second, third = body["holdings"]
    assert {h["verdict"] for h in body["holdings"]} == {"replace_cheaper"}
    # The first sale fits the allowance whole.
    assert first["now"]["tax"] == "0.00" and first["when"]["kind"] == "now"
    assert [leg["tax"] for leg in first["legs"]] == ["0.00"]
    # The second counts the first: the oldest units that fit what is left go now, the rest on
    # 1 April under next year's allowance, and both parts are shown.
    assert D(second["now"]["tax"]) > 0
    assert (second["when"]["kind"], second["when"]["on"]) == ("split", "2027-04-01")
    assert second["when"]["wait_for"] == ["allowance"]
    part, rest = second["legs"]
    assert (part["on"], part["tax"], rest["on"], rest["tax"]) == (
        "2026-12-07",
        "0.00",
        "2027-04-01",
        "0.00",
    )
    assert 0 < D(part["units"]) < 40000 and D(part["units"]) + D(rest["units"]) == 40000
    # The third finds this year's allowance spent and next year's partly taken by the second's
    # rest, so April still costs tax, though less than today.
    assert (third["when"]["kind"], third["when"]["on"]) == ("after", "2027-04-01")
    assert third["when"]["wait_for"] == ["allowance"]
    [april] = third["legs"]
    assert 0 < D(april["tax"]) < D(third["now"]["tax"])


def test_a_gain_above_the_allowance_splits_across_two_years(client: TestClient) -> None:
    # About 2,00,000 of long-term gain with all of this year's 1,25,000 unused.
    buy(client, folio(client), DEAR_NIFTY, "2024-06-10", "14", quantity="77000")

    found = held(ok(client.get("/api/mutual-funds/advice")), DEAR_NIFTY)

    # Selling all of it today or all on 1 April is taxed on about 75,000; split, neither part is.
    assert D(found["now"]["tax"]) > 0
    assert (found["when"]["kind"], found["when"]["wait_for"]) == ("split", ["allowance"])
    part, rest = found["legs"]
    assert (part["tax"], rest["tax"], rest["on"]) == ("0.00", "0.00", "2027-04-01")
    assert D(part["units"]) + D(rest["units"]) == 77000
    assert found["when"]["saving"] == found["now"]["tax"]


def test_an_exit_does_not_wait_for_one_recent_lot(client: TestClient) -> None:
    account_id = folio(client)
    # About 5,00,000 of old units with about 66,000 of long-term gain inside the allowance, and
    # one SIP lot from last month with about 50 of gain.
    buy(client, account_id, SECTOR, "2024-06-10", "14", quantity="31000")
    buy(client, account_id, SECTOR, "2026-11-20", "14.1", quantity="25")

    found = held(ok(client.get("/api/mutual-funds/advice")), SECTOR)

    assert (found["verdict"], found["reason"]) == ("exit_misfit", "sectoral_thematic")
    assert D(found["now"]["tax"]) > 0
    # The old units go now at no tax; only the recent lot waits until it turns long-term.
    assert (found["when"]["kind"], found["when"]["wait_for"]) == ("split", ["long_term"])
    part, rest = found["legs"]
    assert (part["on"], part["units"], part["tax"]) == ("2026-12-07", "31000", "0.00")
    assert (rest["units"], rest["tax"]) == ("25", "0.00")
    assert rest["on"] == found["when"]["on"] > "2027-11-19"


def test_a_losing_lot_in_the_first_leg_shelters_as_much_gain_again(client: TestClient) -> None:
    account_id = folio(client)
    # The sector fund's NAV is 16.1299: a 40,000 loss on the oldest lot, 2,88,000 of long-term
    # gain on the next and 50 on one recent SIP lot.
    buy(client, account_id, SECTOR, "2024-05-10", "18.1299", quantity="20000")
    buy(client, account_id, SECTOR, "2024-06-10", "14.1299", quantity="144000")
    buy(client, account_id, SECTOR, "2026-11-20", "14.1299", quantity="25")

    found = held(ok(client.get("/api/mutual-funds/advice")), SECTOR)

    # The loss and 1,65,000 of gain go today at no tax; the rest fits next year's allowance.
    # Sized without the loss, 82,500 units went today and the plan cost 4,946.50.
    assert (found["when"]["kind"], found["when"]["wait_for"]) == (
        "split",
        ["long_term", "allowance"],
    )
    assert [(leg["on"], leg["units"], leg["tax"]) for leg in found["legs"]] == [
        ("2026-12-07", "102500", "0.00"),
        ("2027-11-21", "61525", "0.00"),
    ]


def test_a_split_counts_losses_carried_in_that_no_gain_absorbs(client: TestClient) -> None:
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    profile |= {"financial_year": 2026, "long_term_loss_carried": "100000"}
    ok(client.put("/api/tax/profile", json=profile))
    # About 3,00,000 of long-term gain: 1,00,000 of carried loss and the 1,25,000 allowance
    # shelter 2,25,000 of it today, and the rest fits next year's allowance.
    buy(client, folio(client), DEAR_NIFTY, "2024-06-10", "14", quantity="115000")

    found = held(ok(client.get("/api/mutual-funds/advice")), DEAR_NIFTY)

    assert found["when"]["kind"] == "split"
    part, rest = found["legs"]
    assert (part["tax"], rest["tax"], rest["on"]) == ("0.00", "0.00", "2027-04-01")
    # About 2,25,000 of gain goes today, not 1,25,000.
    assert D(part["units"]) > 80000


def test_a_credit_risk_exit_does_not_wait_behind_one_recent_lot_with_an_exit_load(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    with Session(clean_ops) as session, session.begin():
        credit = add_scheme(
            session,
            3101,
            "Some Credit Risk Fund",
            "Debt Scheme - Credit Risk Fund",
            SchemeTaxClass.SPECIFIED_DEBT_FUND,
            rate="0.005",
        )
        add_ter(session, RawStore(tmp_path), [credit], "1.00", "1.00")
        set_schedule(
            session,
            3101,
            Schedule(
                unit=ExitLoadUnit.MONTHS,
                tiers=(Tier(12, D(1)),),
                document_url="https://example.com/sid.pdf",
                checked_on=date(2026, 12, 1),
                note=None,
            ),
            now=NOW,
        )
    account_id = folio(client)
    # About 5,00,000 of old units, taxed at the slab rate whenever they are sold, and one SIP lot
    # of about 5,000 whose 1% exit load ends in November 2027.
    buy(client, account_id, 3101, "2024-06-10", "12.1", quantity="37000")
    buy(client, account_id, 3101, "2026-11-20", "13.4", quantity="370")

    found = held(ok(client.get("/api/mutual-funds/advice")), 3101)

    assert (found["verdict"], found["reason"]) == ("exit_misfit", "credit_risk")
    # The old units go today, at the tax they would pay in a year; only the SIP lot waits.
    assert found["when"]["kind"] == "split"
    part, rest = found["legs"]
    assert (part["on"], part["units"], part["load"]) == ("2026-12-07", "37000", "0.00")
    assert rest["units"] == "370" and rest["on"] > "2027-11-19"


def test_a_split_prices_its_first_leg_with_and_without_the_lots_that_cost_the_same_later(
    client: TestClient, clean_ops: Engine, tmp_path: Path
) -> None:
    with Session(clean_ops) as session, session.begin():
        credit = add_scheme(
            session,
            3101,
            "Some Credit Risk Fund",
            "Debt Scheme - Credit Risk Fund",
            SchemeTaxClass.SPECIFIED_DEBT_FUND,
            rate="0.005",
        )
        add_ter(session, RawStore(tmp_path), [credit], "1.00", "1.00")
        set_schedule(
            session,
            3101,
            Schedule(
                unit=ExitLoadUnit.MONTHS,
                tiers=(Tier(12, D(1)),),
                document_url="https://example.com/sid.pdf",
                checked_on=date(2026, 12, 1),
                note=None,
            ),
            now=NOW,
        )
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    ok(client.put("/api/tax/profile", json=profile | {"realised_stcg_equity": "10000"}))
    account_id = folio(client)
    # At the NAV of 13.4885: a 10,000 loss, a 10,000 gain, and a 10,000 loss on a recent lot
    # whose 1% exit load ends in November 2027, all taxed at the slab rate.
    buy(client, account_id, 3101, "2024-05-10", "14.4885", quantity="10000")
    buy(client, account_id, 3101, "2024-06-10", "12.4885", quantity="10000")
    buy(client, account_id, 3101, "2026-11-20", "14.4885", quantity="10000")

    found = held(ok(client.get("/api/mutual-funds/advice")), 3101)

    # The first loss offsets this year's 10,000 of gains and the recent loss the middle lot's
    # gain next year, with no exit load. Sized only with the middle lot, the first leg was
    # every unit, and the plan paid 1,348.85 of exit load for the same tax.
    assert (found["verdict"], found["reason"]) == ("exit_misfit", "credit_risk")
    assert found["when"]["kind"] == "split"
    part, rest = found["legs"]
    assert (part["on"], part["units"], part["load"]) == ("2026-12-07", "10000", "0.00")
    assert (rest["units"], rest["load"]) == ("20000", "0.00")
    assert rest["on"] > "2027-11-19"
    assert D(part["tax"]) + D(rest["tax"]) == D(found["now"]["tax"]) < 0


def test_a_losing_lot_goes_alone_when_this_years_long_term_gains_are_past_the_allowance(
    client: TestClient,
) -> None:
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    ok(client.put("/api/tax/profile", json=profile | {"realised_ltcg_equity": "200000"}))
    account_id = folio(client)
    # At the sector fund's NAV of 16.1299: a 40,000 long-term loss, 1,00,000 of long-term gain
    # and 50 on one recent SIP lot.
    buy(client, account_id, SECTOR, "2024-05-10", "18.1299", quantity="20000")
    buy(client, account_id, SECTOR, "2024-06-10", "14.1299", quantity="50000")
    buy(client, account_id, SECTOR, "2026-11-20", "14.1299", quantity="25")

    found = held(ok(client.get("/api/mutual-funds/advice")), SECTOR)

    # The loss alone today lowers the tax on this year's gains; the gain fits next year's
    # allowance. Counting the loss against 40,000 of gain today, the plan saved nothing.
    assert found["when"]["kind"] == "split"
    part, rest = found["legs"]
    assert (part["on"], part["units"], rest["units"], rest["tax"]) == (
        "2026-12-07",
        "20000",
        "50025",
        "0.00",
    )
    assert D(part["tax"]) < 0


def test_an_exit_split_that_costs_the_same_either_way_sells_the_larger_first_leg_today(
    client: TestClient,
) -> None:
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    ok(client.put("/api/tax/profile", json=profile | {"realised_ltcg_equity": "75000"}))
    account_id = folio(client)
    # At the sector fund's NAV of 16.1299, with 50,000 of this year's allowance left: a 40,000
    # long-term loss, 90,000 of long-term gain and one recent SIP lot.
    buy(client, account_id, SECTOR, "2024-05-10", "17.1299", quantity="40000")
    buy(client, account_id, SECTOR, "2024-06-10", "15.1299", quantity="90000")
    buy(client, account_id, SECTOR, "2026-11-20", "14.1299", quantity="10")

    found = held(ok(client.get("/api/mutual-funds/advice")), SECTOR)

    # Both old lots today net 50,000 of gain inside the allowance. Without the loss counted,
    # 90,000 units went today and 40,000 waited a year for next year's allowance, at the same
    # tax of nothing.
    assert found["when"]["kind"] == "split"
    part, rest = found["legs"]
    assert (part["on"], part["units"], part["tax"]) == ("2026-12-07", "130000", "0.00")
    assert (rest["units"], rest["tax"]) == ("10", "0.00")


def test_a_split_is_sized_from_the_allowance_left_after_loss_set_off(client: TestClient) -> None:
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    # 1,25,000 of long-term gains less 25,000 of carried long-term losses leaves 25,000 of the
    # allowance.
    profile |= {
        "financial_year": 2026,
        "realised_ltcg_equity": "125000",
        "long_term_loss_carried": "25000",
    }
    ok(client.put("/api/tax/profile", json=profile))
    # About 1,50,000 of long-term gain.
    buy(client, folio(client), DEAR_NIFTY, "2024-06-10", "14", quantity="57000")

    found = held(ok(client.get("/api/mutual-funds/advice")), DEAR_NIFTY)

    assert D(found["now"]["tax"]) > 0
    assert (found["when"]["kind"], found["when"]["wait_for"]) == ("split", ["allowance"])
    part, rest = found["legs"]
    assert (part["tax"], rest["tax"], rest["on"]) == ("0.00", "0.00", "2027-04-01")
    # About 25,000 of gain goes today.
    assert 9000 < D(part["units"]) < 10000


def test_next_years_allowance_is_credited_only_when_it_lowers_the_tax(
    client: TestClient,
) -> None:
    # This year's allowance is already spent by gains made outside the ledger.
    profile = ok(client.get("/api/tax/profile"))
    profile.pop("updated_at")
    ok(client.put("/api/tax/profile", json=profile | {"realised_ltcg_equity": "125000"}))
    first, second = folio(client), folio(client, "999")
    # About 3,00,000 of long-term gain, sold on 1 April, spends all of next year's allowance.
    buy(client, first, DEAR_NIFTY, "2024-06-10", "14", quantity="115000")
    # A long-term lot and one that turns long-term in April 2027, after that.
    buy(client, second, DEAR_NIFTY, "2024-06-10", "14", quantity="1000")
    buy(client, second, DEAR_NIFTY, "2026-04-15", "14", quantity="1000")

    body = ok(client.get("/api/mutual-funds/advice"))
    mine = {h["account_id"]: h for h in body["holdings"]}

    assert (mine[first]["when"]["kind"], mine[first]["when"]["on"]) == ("after", "2027-04-01")
    assert mine[first]["when"]["wait_for"] == ["allowance"]
    # Waiting lowers the tax only because a lot turns long-term: next year's allowance is gone,
    # so the lot already long-term costs the same today and goes now.
    later = mine[second]["when"]
    assert (later["kind"], later["wait_for"]) == ("split", ["long_term"])
    part, rest = mine[second]["legs"]
    assert (part["on"], part["units"]) == ("2026-12-07", "1000")
    assert rest["on"] > "2027-04-01"
    assert D(part["tax"]) + D(rest["tax"]) < D(mine[second]["now"]["tax"])


def test_a_payout_plan_switches_to_the_growth_twin_and_says_so(client: TestClient) -> None:
    account_id = folio(client)
    buy(client, account_id, IDCW_REGULAR, "2025-01-10", "14")
    buy(client, account_id, GROWTH_REGULAR_NO_TWIN, "2025-01-10", "14")

    body = ok(client.get("/api/mutual-funds/advice"))
    payout = held(body, IDCW_REGULAR)
    assert (payout["verdict"], payout["peer"]["amfi_code"]) == (
        "switch_to_direct",
        IDCW_GROWTH_DIRECT,
    )
    assert payout["also"] == ["twin_is_growth"]
    # A growth plan is never sent to a payout plan: with no direct growth twin it is withheld.
    lone = held(body, GROWTH_REGULAR_NO_TWIN)
    assert (lone["verdict"], lone["reason"], lone["peer"]) == (
        "withheld",
        "no_direct_twin",
        None,
    )
    assert lone["now"] is None


def test_an_elss_exit_sells_unlocked_units_and_lists_each_lock(client: TestClient) -> None:
    account_id = folio(client)
    buy(client, account_id, TAX_SAVER, "2022-01-10", "12")
    buy(client, account_id, TAX_SAVER, "2025-01-10", "14")
    first = held(ok(client.get("/api/mutual-funds/advice")), TAX_SAVER)
    assert (first["verdict"], first["reason"]) == ("keep", "elss_no_new_money")
    assert first["when"]["kind"] == "stop_new_money"
    assert first["locks"] == [{"until": "2028-01-10", "units": "100"}]

    put = client.put(
        f"/api/mutual-funds/holdings/{account_id}/{TAX_SAVER}/bucket", json={"bucket": "short"}
    )
    assert put.status_code == 204
    found = held(ok(client.get("/api/mutual-funds/advice")), TAX_SAVER)
    assert (found["verdict"], found["reason"]) == ("exit_misfit", "equity_too_soon")
    # The unlocked units go now, and the locked ones keep their unlock date.
    assert (found["now"]["units"], found["now"]["locked_units"]) == ("100", "100")
    assert (found["when"]["kind"], [leg["units"] for leg in found["legs"]]) == ("now", ["100"])
    assert found["locks"] == [{"until": "2028-01-10", "units": "100"}]

    # With every unit locked, the first unlock is the day to sell, past the preview's reach.
    locked = folio(client, "888")
    buy(client, locked, TAX_SAVER, "2025-01-10", "14")
    put = client.put(
        f"/api/mutual-funds/holdings/{locked}/{TAX_SAVER}/bucket", json={"bucket": "short"}
    )
    assert put.status_code == 204
    body = ok(client.get("/api/mutual-funds/advice"))
    waiting = next(h for h in body["holdings"] if h["account_id"] == locked)
    assert (waiting["when"]["kind"], waiting["when"]["on"], waiting["when"]["wait_for"]) == (
        "after",
        "2028-01-10",
        ["lock"],
    )
    assert waiting["legs"] == []


def test_a_holding_the_latest_cas_did_not_reconcile_gets_no_switch_sale_or_tax(
    client: TestClient, clean_ops: Engine
) -> None:
    by_cas = folio(client, "111")
    buy(client, by_cas, FLEXI_REGULAR, "2025-01-10", "14")
    buy(client, by_cas, DEAR_NIFTY, "2025-01-10", "14")
    buy(client, by_cas, SECTOR, "2025-01-10", "14")
    # Entered by hand in the statement's folio, and in a folio no statement names.
    buy(client, by_cas, HELD_LIQUID, "2025-01-10", "13")
    by_hand = folio(client, "222")
    buy(client, by_hand, FLEXI_REGULAR, "2025-01-10", "14")
    unread = folio(client, "333")
    buy(client, unread, BAF_REGULAR, "2025-01-10", "14")
    reason = "The purchase on 10 Jan 2025 differs from the row an earlier statement stored."
    with Session(clean_ops) as session, session.begin():
        codes = {s.id: s.amfi_code for s in session.scalars(select(Scheme))}
        for row in session.scalars(select(Transaction)):
            if row.account_id == unread or (
                row.account_id == by_cas and codes[row.scheme_id] != HELD_LIQUID  # type: ignore[index]
            ):
                row.source, row.source_ref = Source.CAS, f"cas-row/2:{row.id}"
        session.add(
            CasImport(
                imported_at=NOW,
                file_type="CAMS",
                period_from=date(2020, 1, 1),
                period_to=date(2026, 12, 4),
                parser="cas/2; casparser 1.4.1; pypdfium2 5.15.2",
                digest="0" * 64,
                folios=2,
                schemes=3,
                imported=0,
                already_imported=1,
                blocked=2,
                transactions_added=0,
                transactions_on_file=1,
                details={
                    "blocked": [
                        {
                            "amc": "Test AMC",
                            "name": "Some Flexi Cap Fund",
                            "reasons": [reason],
                            "account_ids": [by_cas],
                            "amfi_code": FLEXI_REGULAR,
                        },
                        {
                            "amc": "Test AMC",
                            "name": "Some Balanced Advantage Fund",
                            "reasons": ["The statement prints no ISIN for it."],
                            "account_ids": [unread],
                            "amfi_code": None,
                        },
                    ],
                    "reconciled": [{"account_id": by_cas, "amfi_code": DEAR_NIFTY, "units": "100"}],
                    "notes": [],
                    "warnings": [],
                },
            )
        )

    body = ok(client.get("/api/mutual-funds/advice"))

    assert body["cas_statement_date"] == "2026-12-04"
    mine = {(h["account_id"], h["fund"]["amfi_code"]): h for h in body["holdings"]}
    # Blocked: the ledger still holds what an earlier statement said, so nothing is sized.
    blocked = mine[by_cas, FLEXI_REGULAR]
    assert (blocked["verdict"], blocked["reason"]) == ("withheld", "cas_not_reconciled")
    assert blocked["cas"] == {
        "state": "blocked",
        "statement_date": "2026-12-04",
        "reasons": [reason],
    }
    assert blocked["now"] is None and blocked["legs"] == []
    assert blocked["peer"] is None
    # Not in the statement at all, and in a folio whose unnamed scheme was blocked.
    unlisted = mine[by_cas, SECTOR]
    assert (unlisted["verdict"], unlisted["cas"]["state"]) == ("withheld", "unlisted")
    assert unlisted["now"] is None
    unnamed = mine[unread, BAF_REGULAR]
    assert (unnamed["reason"], unnamed["cas"]["state"]) == ("cas_not_reconciled", "unnamed")
    assert unnamed["cas"]["reasons"] == ["The statement prints no ISIN for it."]
    # Reconciled: judged as before, and says which statement confirmed its units.
    reconciled = mine[by_cas, DEAR_NIFTY]
    assert (reconciled["verdict"], reconciled["reason"]) == ("replace_cheaper", "index_dearer")
    assert reconciled["cas"] == {
        "state": "reconciled",
        "statement_date": "2026-12-04",
        "reasons": [],
    }
    assert reconciled["now"] is not None
    # Entered by hand with no statement involved: unaffected.
    manual = mine[by_hand, FLEXI_REGULAR]
    assert (manual["verdict"], manual["cas"]) == ("switch_to_direct", None)
    assert manual["now"]["units"] == "100"
    # Entered by hand in a folio the statement covers, which does not list it: the registrar
    # shows no units of it there.
    assert mine[by_cas, HELD_LIQUID]["cas"]["state"] == "unlisted"
    assert mine[by_cas, HELD_LIQUID]["reason"] == "cas_not_reconciled"
    # The statement blocked schemes and runs into this financial year: tax may miss their sales.
    assert body["cas_sales_may_be_missing"] is True


def test_before_any_cas_import_there_is_no_statement_date(client: TestClient) -> None:
    buy(client, folio(client), FLEXI_REGULAR, "2025-01-10", "14")

    body = ok(client.get("/api/mutual-funds/advice"))

    assert body["cas_statement_date"] is None
    assert body["holdings"][0]["cas"] is None
    assert body["cas_sales_may_be_missing"] is False


def cas_import(session: Session, on: date, reconciled: list[dict[str, Any]]) -> None:
    session.add(
        CasImport(
            imported_at=NOW,
            file_type="CAMS",
            period_from=date(2020, 1, 1),
            period_to=on,
            parser="cas/2; casparser 1.4.1; pypdfium2 5.15.2",
            digest="0" * 64,
            folios=1,
            schemes=1,
            imported=1,
            already_imported=0,
            blocked=0,
            transactions_added=1,
            transactions_on_file=0,
            details={"blocked": [], "reconciled": reconciled, "notes": [], "warnings": []},
        )
    )


def test_an_import_committed_during_a_read_does_not_mix_into_its_advice(
    client: TestClient, clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    account_id = folio(client)
    buy(client, account_id, DEAR_NIFTY, "2025-01-10", "14")
    with Session(clean_ops) as session, session.begin():
        session.execute(update(Transaction).values(source=Source.CAS, source_ref="cas:first"))
        confirmed = {"account_id": account_id, "amfi_code": DEAR_NIFTY}
        cas_import(session, date(2026, 12, 4), [confirmed | {"units": "100"}])
    read_books = advice_read._held_books

    def books_then_an_import(session: Session) -> Any:
        found = read_books(session)
        # A second statement that doubles the holding commits once the lots are read.
        with Session(clean_ops) as other, other.begin():
            entry = Entry(TransactionType.BUY, date(2026, 12, 5), D(100), D(14), D(0), False, None)
            row = ledger.add_transaction(other, account_id, SchemeRef(DEAR_NIFTY), entry, now=NOW)
            row.source, row.source_ref = Source.CAS, "cas:second"
            cas_import(other, date(2026, 12, 5), [confirmed | {"units": "200"}])
        monkeypatch.setattr(advice_read, "_held_books", read_books)
        return found

    monkeypatch.setattr(advice_read, "_held_books", books_then_an_import)

    during = ok(client.get("/api/mutual-funds/advice"))
    after = ok(client.get("/api/mutual-funds/advice"))

    # The read in flight sees the book as it was when it began: one statement, 100 units.
    assert during["cas_statement_date"] == "2026-12-04"
    [held_then] = during["holdings"]
    assert (held_then["units"], held_then["cas"]["state"]) == ("100", "reconciled")
    assert held_then["now"]["units"] == "100"
    assert after["cas_statement_date"] == "2026-12-05"
    assert held(after, DEAR_NIFTY)["units"] == "200"
