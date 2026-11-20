from collections.abc import Iterator, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from company_seed import EARLY, LATER, NET_PROFIT, NOW, Y0, Y1, Y2, Lines, add_lines, add_members
from company_seed import artifact as add_artifact
from conftest import FakeClock
from fastapi.testclient import TestClient
from screen_seed import add_cap_list, add_run, bar, settings_body, weekdays_before
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.companies import sets
from alphapulse.companies.metrics import (
    EQUITY,
    OPERATING_CASH_FLOW,
    OPERATING_PROFIT,
    REVENUE,
    TOTAL_LIABILITY,
)
from alphapulse.models import AuditLog, Instrument
from alphapulse.raw_store import RawStore
from alphapulse.screen import gates
from alphapulse.screen.funnel import (
    InvalidScreenSettingsError,
    NameRow,
    Screen,
    ScreenSettings,
    ScreenStep,
    screen_run,
    set_screen_settings,
)
from alphapulse.screen.gates import Gate, GateOutcome
from alphapulse.settings import Settings

Y3, Y4 = date(2023, 3, 1), date(2022, 3, 1)
YEARS = (Y0, Y1, Y2, Y3, Y4)

# Capital goods is scored on operating margin alone and the financials on ROE alone.
NON_FINANCIAL_SET = "metrics:\n  - {id: operating_margin, weight: 1, min_years: 1, source: test}\n"
FINANCIAL_SET = "metrics:\n  - {id: roe, weight: 1, min_years: 2, source: test}\n"


@pytest.fixture(autouse=True)
def metric_sets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = tmp_path / "sets"
    directory.mkdir()
    (directory / "default.yaml").write_text(NON_FINANCIAL_SET, encoding="utf-8")
    for code in ("banks", "nbfc", "insurance", "capital_markets"):
        (directory / f"{code}.yaml").write_text(FINANCIAL_SET, encoding="utf-8")
    loaded = sets.load_sets(directory)
    monkeypatch.setattr(sets, "shipped", lambda: loaded)


def books(
    margin: str | None,
    *,
    liabilities: str | None = "100",
    cash: Mapping[date, str] | None = None,
    equity: str = "100",
) -> Lines:
    """Revenue and equity of 100, so the margin is the operating profit and liabilities to
    equity is the liabilities over 100. Operating cash flow is positive in all 5 years unless
    `cash` says otherwise.
    """
    lines: dict[Any, Mapping[date, str]] = {
        REVENUE: {Y1: "100", Y0: "100"},
        NET_PROFIT: {Y1: "10", Y0: "10"},
        EQUITY: {Y0: equity},
        OPERATING_CASH_FLOW: cash if cash is not None else dict.fromkeys(YEARS, "1"),
    }
    if margin is not None:
        lines[OPERATING_PROFIT] = {Y0: margin}
    if liabilities is not None:
        lines[TOTAL_LIABILITY] = {Y0: liabilities}
    return lines


def cash(*values: str) -> dict[date, str]:
    """Operating cash flow from the newest year back."""
    return dict(zip(YEARS, values, strict=False))


# Operating margins 50, 40, 30, 20, 30, 10 and 45 have median 30 and MAD 10, so S1 ranks 1st,
# S7 2nd, S2 3rd, S3 and S5 tie 4th and 5th by symbol, S4 6th and S6 7th. S8 has no margin.
CAPITAL_GOODS: Mapping[str, Lines] = {
    "S1": books("50", cash=cash("-1", "-1", "-1", "1", "1")),
    "S2": books("40", cash=cash("-1", "1", "-1", "1", "1")),
    "S3": books("30", cash=cash("-1", "-1")),
    "S4": books("20", liabilities="401"),
    "S5": books("30", liabilities="400"),
    "S6": books("10", liabilities=None),
    "S7": books("45"),
    "S8": books(None),
}
# S9 is a bank with negative cash flow every year and liabilities 20 times equity. S10, in
# capital goods, owes more than it owns.
BANK = books(None, liabilities="2000", cash=cash("-1", "-1", "-1", "-1", "-1"))
NEGATIVE_EQUITY = books(None, liabilities="500", equity="-50")


def seed(session: Session, store: RawStore) -> int:
    """Nine capital goods members and a bank, all large caps trading ₹100 crore a day, and a
    run that holds both sectors. Returns the run's id.
    """
    ids = add_members(
        session, store, ["capital_goods"] * len(CAPITAL_GOODS) + ["banks", "capital_goods"]
    )
    add_cap_list(session, {f"INE{n:08d}0": n for n in range(1, len(ids) + 1)})
    source = add_artifact(session, store)
    every = [*CAPITAL_GOODS.values(), BANK, NEGATIVE_EQUITY]
    for instrument_id, lines in zip(ids, every, strict=True):
        add_lines(session, source, instrument_id, lines)
        days = weekdays_before(NOW.astimezone(IST).date(), 20)
        session.add_all(bar(instrument_id, day, "100") for day in days)
    session.flush()
    return add_run(session, NOW, {"capital_goods": ("1.0", False), "banks": ("0.8", False)})


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


@pytest.fixture
def seeded(session: Session, store: RawStore) -> int:
    return seed(session, store)


def by_symbol(found: Screen) -> dict[str, NameRow]:
    return {name.symbol or "": name for name in found.names}


def verdict(row: NameRow, gate: Gate) -> tuple[GateOutcome, str]:
    (check,) = (check for check in row.gates if check.gate == gate)
    return check.outcome, check.detail


def shortlist(found: Screen) -> list[str]:
    return [name.symbol or "" for name in found.names if name.dropped_at is None]


def instrument(session: Session, symbol: str) -> Instrument:
    return session.scalars(select(Instrument).where(Instrument.symbol == symbol)).one()


def test_negative_cash_flow_in_3_of_5_years_drops_and_2_of_5_passes(
    session: Session, seeded: int
) -> None:
    names = by_symbol(screen_run(session, seeded))

    assert (names["S1"].dropped_at, names["S1"].reason) == (
        ScreenStep.QUALITY,
        "Operating cash flow was negative in 3 of its last 5 stored years (Mar 2024, Mar 2025, "
        "Mar 2026); the gate drops 3 or more.",
    )
    assert verdict(names["S2"], Gate.NEGATIVE_OCF) == (
        GateOutcome.PASSED,
        "Operating cash flow negative in 2 of its last 5 stored years.",
    )
    assert names["S2"].dropped_at is None


def test_fewer_years_stored_than_the_count_passes_with_a_note(
    session: Session, seeded: int
) -> None:
    names = by_symbol(screen_run(session, seeded))

    assert verdict(names["S3"], Gate.NEGATIVE_OCF) == (
        GateOutcome.NOT_JUDGED,
        "Operating cash flow not judged: fewer than 3 years stored (2).",
    )
    assert names["S3"].dropped_at is None


def test_the_count_is_a_setting_and_the_gate_can_be_turned_off(
    session: Session, seeded: int
) -> None:
    set_screen_settings(session, ScreenSettings(negative_ocf_years=2), now=NOW)
    two = by_symbol(screen_run(session, seeded))
    set_screen_settings(session, ScreenSettings(negative_ocf_gate=False), now=NOW)
    off = by_symbol(screen_run(session, seeded))

    assert [two[s].dropped_at for s in ("S1", "S2", "S3")] == [ScreenStep.QUALITY] * 3
    assert verdict(off["S1"], Gate.NEGATIVE_OCF) == (
        GateOutcome.OFF,
        "Off in the screen settings.",
    )
    assert off["S1"].dropped_at is None


def test_cash_flow_known_after_the_run_is_not_read(
    session: Session, store: RawStore, seeded: int
) -> None:
    s2 = instrument(session, "S2").id
    add_lines(
        session,
        add_artifact(session, store),
        s2,
        {OPERATING_CASH_FLOW: {Y1: "-1"}},
        known_from=LATER,
    )

    assert by_symbol(screen_run(session, seeded))["S2"].dropped_at is None


def test_leverage_above_the_limit_drops_and_at_the_limit_passes(
    session: Session, seeded: int
) -> None:
    names = by_symbol(screen_run(session, seeded))

    assert (names["S4"].dropped_at, names["S4"].reason) == (
        ScreenStep.QUALITY,
        "Total liabilities to equity 4.01 is above the Capital goods limit of 4.0.",
    )
    assert verdict(names["S5"], Gate.LEVERAGE) == (
        GateOutcome.PASSED,
        "Total liabilities to equity 4.00, within the Capital goods limit of 4.0.",
    )
    assert names["S5"].dropped_at is None


def test_a_sectors_limit_is_its_own(session: Session, seeded: int) -> None:
    raised = ScreenSettings.parse(**settings_text(leverage_limits={"capital_goods": "5"}))
    set_screen_settings(session, raised, now=NOW)

    assert by_symbol(screen_run(session, seeded))["S4"].dropped_at is None


def test_a_missing_leverage_value_passes_with_a_note(session: Session, seeded: int) -> None:
    names = by_symbol(screen_run(session, seeded))

    assert verdict(names["S6"], Gate.LEVERAGE) == (
        GateOutcome.NOT_JUDGED,
        "Total liabilities to equity not judged: no total liabilities for Mar 2026.",
    )
    assert names["S6"].dropped_at is None


def test_equity_that_is_not_positive_fails_any_limit(session: Session, seeded: int) -> None:
    owes = by_symbol(screen_run(session, seeded))["S10"]

    assert (owes.dropped_at, owes.reason) == (
        ScreenStep.QUALITY,
        "Total equity is ₹-50.00 crore at Mar 2026, not positive, so its liabilities exceed its "
        "assets.",
    )


def test_financials_are_exempt_from_cash_flow_and_leverage(session: Session, seeded: int) -> None:
    bank = by_symbol(screen_run(session, seeded))["S9"]

    assert verdict(bank, Gate.NEGATIVE_OCF) == (GateOutcome.EXEMPT, "Not applied to financials.")
    assert verdict(bank, Gate.LEVERAGE) == (GateOutcome.EXEMPT, "Not applied to financials.")
    assert bank.dropped_at != ScreenStep.QUALITY


def test_an_auditor_concern_drops_the_name_until_cleared(session: Session, seeded: int) -> None:
    s7 = instrument(session, "S7")
    gates.set_concern(session, s7, "  Qualified opinion on FY26 accounts. ", now=NOW)
    flagged = screen_run(session, seeded)
    gates.clear_concern(session, s7, now=NOW)
    cleared = screen_run(session, seeded)

    assert (by_symbol(flagged)["S7"].dropped_at, by_symbol(flagged)["S7"].reason) == (
        ScreenStep.QUALITY,
        "Auditor concern set by hand on 20 Nov 2026: Qualified opinion on FY26 accounts.",
    )
    assert [c.reason for c in flagged.concerns] == ["Qualified opinion on FY26 accounts."]
    assert by_symbol(cleared)["S7"].dropped_at is None
    assert cleared.concerns == ()


def test_pledge_is_listed_without_a_source_and_drops_no_one(session: Session, seeded: int) -> None:
    found = screen_run(session, seeded)

    pledge = next(rule for rule in found.gates if rule.gate == Gate.PLEDGE)
    assert (pledge.applied, pledge.detail) == (
        False,
        "No data source: Upstox sends no pledge figure.",
    )
    assert all(check.gate != Gate.PLEDGE for name in found.names for check in name.gates)


def test_the_shortlist_is_the_top_k_per_sector_ranked_against_the_whole_sector(
    session: Session, seeded: int
) -> None:
    set_screen_settings(session, ScreenSettings(top_k=2), now=NOW)
    gates.set_concern(session, instrument(session, "S7"), "Qualified opinion.", now=NOW)

    found = screen_run(session, seeded)
    names = by_symbol(found)
    ranked = {s: names[s].company for s in ("S2", "S3", "S5")}

    # S1 and S7 rank above S2 but fail a gate; S3 and S5 tie and S3 wins on its symbol.
    assert shortlist(found) == ["S2", "S3"]
    assert {s: (c.rank, c.ranked) for s, c in ranked.items() if c} == {
        "S2": (3, 7),
        "S3": (4, 7),
        "S5": (5, 7),
    }
    assert ranked["S3"] and ranked["S5"]
    assert ranked["S3"].composite == ranked["S5"].composite
    assert (names["S5"].dropped_at, names["S5"].reason) == (
        ScreenStep.WITHIN_SECTOR,
        "Company score +0.00, 5th of 7 in Capital goods. 2 names that passed the gates rank "
        "higher, and the screen keeps 2 per sector.",
    )


def test_a_name_without_a_company_score_drops(session: Session, seeded: int) -> None:
    names = by_symbol(screen_run(session, seeded))

    assert (names["S8"].dropped_at, names["S8"].reason) == (
        ScreenStep.WITHIN_SECTOR,
        "No company score: none of the metrics weighed in Capital goods has a Z for it.",
    )
    assert names["S9"].reason == (
        "No company score: none of the metrics weighed in Banks has a Z for it."
    )


def test_counts_cover_all_six_steps_under_the_defaults(session: Session, seeded: int) -> None:
    found = screen_run(session, seeded)

    assert [(s.step, s.entered, s.dropped, s.passed) for s in found.steps] == [
        (ScreenStep.NIFTY_500, 10, 0, 10),
        (ScreenStep.SECTORS, 10, 0, 10),
        (ScreenStep.MARKET_CAP, 10, 0, 10),
        (ScreenStep.LIQUIDITY, 10, 0, 10),
        (ScreenStep.QUALITY, 10, 3, 7),
        (ScreenStep.WITHIN_SECTOR, 7, 2, 5),
    ]
    assert shortlist(found) == ["S2", "S3", "S5", "S6", "S7"]


def settings_text(**change: Any) -> dict[str, Any]:
    """`ScreenSettings.parse` arguments: the defaults with `change` applied."""
    limits = {code: "4.0" for code in ScreenSettings().leverage_limits}
    text: dict[str, Any] = {
        "large_mid_floor": "10",
        "small_floor": "25",
        "negative_ocf_gate": True,
        "negative_ocf_years": "3",
        "leverage_gate": True,
        "leverage_limits": limits,
        "top_k": "5",
    }
    if "leverage_limits" in change:
        change = change | {"leverage_limits": limits | change["leverage_limits"]}
    return text | change


@pytest.mark.parametrize(
    "change",
    [
        {"top_k": "0"},
        {"top_k": "21"},
        {"negative_ocf_years": "0"},
        {"negative_ocf_years": "6"},
        {"leverage_limits": {"capital_goods": "0.05"}},
        {"leverage_limits": {"capital_goods": "100.5"}},
        {"leverage_limits": {"capital_goods": "4.123"}},
        {"leverage_limits": {"capital_goods": "-1"}},
        {"leverage_limits": {"banks": "4.0"}},
    ],
)
def test_settings_out_of_range_are_refused(change: dict[str, Any]) -> None:
    with pytest.raises(InvalidScreenSettingsError):
        ScreenSettings.parse(**settings_text(**change))


def test_parsed_settings_keep_every_field() -> None:
    parsed = ScreenSettings.parse(
        **settings_text(
            negative_ocf_gate=False,
            negative_ocf_years="4",
            leverage_gate=False,
            leverage_limits={"it": "2.5"},
            top_k="20",
        )
    )

    assert (parsed.negative_ocf_gate, parsed.negative_ocf_years) == (False, 4)
    assert (parsed.leverage_gate, parsed.top_k) == (False, 20)
    assert str(parsed.leverage_limits["it"]) == "2.5"
    assert "banks" not in parsed.leverage_limits


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def audited(engine: Engine, *actions: str) -> list[AuditLog]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(AuditLog).where(AuditLog.action.in_(actions)).order_by(AuditLog.id)
            )
        )


def screen(client: TestClient) -> dict[str, Any]:
    # The only run, its id restarted by `clean_ops`.
    found: dict[str, Any] = client.get("/api/screen/runs/1").json()
    return found


def row(found: dict[str, Any], symbol: str) -> dict[str, Any]:
    return next(name for name in found["names"] if name["symbol"] == symbol)


S2_ISIN = "INE000000020"


def test_an_auditor_concern_is_set_listed_and_cleared_through_the_api(
    client: TestClient, clean_ops: Engine
) -> None:
    put = client.put(
        f"/api/screen/auditor-concerns/{S2_ISIN}",
        json={"reason": "  Qualified opinion on FY26 accounts. "},
    )
    flagged = screen(client)
    again = client.put(
        f"/api/screen/auditor-concerns/{S2_ISIN}",
        json={"reason": "Qualified opinion on FY26 accounts."},
    )
    cleared = client.delete(f"/api/screen/auditor-concerns/{S2_ISIN}")
    after = screen(client)
    cleared_again = client.delete(f"/api/screen/auditor-concerns/{S2_ISIN}")

    assert put.status_code == again.status_code == 200
    assert put.json() | {"instrument_id": 0} == {
        "instrument_id": 0,
        "isin": S2_ISIN,
        "symbol": "S2",
        "name": "Company 2",
        "reason": "Qualified opinion on FY26 accounts.",
        "set_at": "2026-11-20T10:00:00+05:30",
    }
    assert [c["symbol"] for c in flagged["auditor_concerns"]] == ["S2"]
    assert (row(flagged, "S2")["dropped_at"], row(flagged, "S2")["reason"]) == (
        "quality",
        "Auditor concern set by hand on 20 Nov 2026: Qualified opinion on FY26 accounts.",
    )
    assert cleared.status_code == cleared_again.status_code == 204
    assert after["auditor_concerns"] == []
    assert row(after, "S2")["dropped_at"] is None
    trail = [
        (a.action, a.entity_id, a.before, a.after)
        for a in audited(clean_ops, "set_auditor_concern", "clear_auditor_concern")
    ]
    assert trail == [
        ("set_auditor_concern", S2_ISIN, None, {"reason": "Qualified opinion on FY26 accounts."}),
        (
            "clear_auditor_concern",
            S2_ISIN,
            {"reason": "Qualified opinion on FY26 accounts."},
            None,
        ),
    ]


@pytest.mark.parametrize(
    ("isin", "body", "status"),
    [
        (S2_ISIN, {"reason": "   "}, 422),
        (S2_ISIN, {"reason": "x" * 501}, 422),
        (S2_ISIN, {}, 422),
        ("INE999999990", {"reason": "Qualified opinion."}, 404),
    ],
)
def test_a_refused_concern_changes_nothing(
    client: TestClient, clean_ops: Engine, isin: str, body: dict[str, Any], status: int
) -> None:
    response = client.put(f"/api/screen/auditor-concerns/{isin}", json=body)

    assert response.status_code == status
    assert screen(client)["auditor_concerns"] == []
    assert audited(clean_ops, "set_auditor_concern") == []


def test_the_api_sends_each_steps_count_the_gates_and_the_shortlist(client: TestClient) -> None:
    found = screen(client)

    assert [(s["step"], s["entered"], s["dropped"], s["passed"]) for s in found["steps"]][4:] == [
        ("quality", 10, 3, 7),
        ("within_sector", 7, 2, 5),
    ]
    assert [g["gate"] for g in found["gates"]] == [
        "negative_ocf",
        "leverage",
        "pledge",
        "auditor_concern",
    ]
    s2 = row(found, "S2")
    assert (s2["composite"], s2["sector_rank"], s2["sector_ranked"], s2["partial"]) == (
        "0.6745",
        3,
        7,
        False,
    )
    assert [g["outcome"] for g in s2["gates"]] == ["passed", "passed", "passed"]
    assert row(found, "S9")["gates"][0] == {
        "gate": "negative_ocf",
        "outcome": "exempt",
        "detail": "Not applied to financials.",
    }


def test_settings_start_at_the_defaults_and_the_same_again_writes_nothing(
    client: TestClient, clean_ops: Engine
) -> None:
    found = client.get("/api/screen/settings").json()
    same = client.put("/api/screen/settings", json=settings_body())

    assert {key: value for key, value in found.items() if key != "leverage_limits"} == {
        "large_mid_floor": "10",
        "small_floor": "25",
        "negative_ocf_gate": True,
        "negative_ocf_years": "3",
        "leverage_gate": True,
        "top_k": "5",
    }
    limits = {limit["sector_code"]: limit["limit"] for limit in found["leverage_limits"]}
    assert set(limits.values()) == {"4.0"}
    assert len(limits) == 20
    assert not {"banks", "nbfc", "insurance", "capital_markets"} & set(limits)
    assert same.status_code == 200
    assert audited(clean_ops, "set_screen") == []


def test_saved_settings_apply_to_the_next_read_and_are_audited(
    client: TestClient, clean_ops: Engine
) -> None:
    body = settings_body(top_k="2", negative_ocf_gate=False)
    body["leverage_limits"] = [
        limit | {"limit": "5"} if limit["sector_code"] == "capital_goods" else limit
        for limit in body["leverage_limits"]
    ]

    saved = client.put("/api/screen/settings", json=body)
    found = screen(client)

    assert saved.status_code == 200
    assert (saved.json()["top_k"], saved.json()["negative_ocf_gate"]) == ("2", False)
    assert [name["symbol"] for name in found["names"] if name["dropped_at"] is None] == [
        "S1",
        "S7",
    ]
    (audit,) = audited(clean_ops, "set_screen")
    assert audit.after is not None
    assert audit.after["leverage_limits"]["capital_goods"] == "5"
    assert (audit.after["top_k"], audit.after["negative_ocf_gate"]) == (2, False)


@pytest.mark.parametrize(
    "change",
    [
        {"top_k": "0"},
        {"top_k": 5},
        {"negative_ocf_years": "6"},
        {"negative_ocf_gate": "true"},
        {"leverage_limits": []},
        {"leverage_limits": [{"sector_code": "banks", "limit": "4.0"}]},
        {"extra": 1},
        {"large_mid_floor": "\uff11\uff10"},
    ],
)
def test_refused_settings_change_nothing(
    client: TestClient, clean_ops: Engine, change: dict[str, Any]
) -> None:
    response = client.put("/api/screen/settings", json=settings_body(**change))

    assert response.status_code == 422
    assert audited(clean_ops, "set_screen") == []
    assert client.get("/api/screen/settings").json()["top_k"] == "5"


def test_a_sectors_limit_given_twice_is_refused(client: TestClient) -> None:
    body = settings_body()
    body["leverage_limits"] = [*body["leverage_limits"], {"sector_code": "it", "limit": "3"}]

    assert client.put("/api/screen/settings", json=body).status_code == 422


def test_settings_saved_before_the_gates_existed_read_with_the_defaults(
    session: Session,
) -> None:
    old = {"large_mid_floor": 12, "small_floor": 30}

    found = ScreenSettings.from_json(old)

    assert found == ScreenSettings(large_mid_floor=12, small_floor=30)


def test_concerns_are_kept_with_their_time(session: Session, store: RawStore) -> None:
    (only,) = add_members(session, store, ["it"])
    company = session.get_one(Instrument, only)
    gates.set_concern(session, company, "Going concern doubt.", now=EARLY)
    gates.set_concern(session, company, "Going concern doubt, FY26.", now=NOW)

    (concern,) = gates.concerns(session).values()
    assert (concern.reason, concern.set_at) == ("Going concern doubt, FY26.", NOW)
    assert isinstance(concern.set_at, datetime)
