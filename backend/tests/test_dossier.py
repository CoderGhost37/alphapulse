import calendar
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from company_seed import (
    NET_PROFIT,
    NOW,
    Y0,
    Y1,
    Y2,
    Y3,
    Lines,
    add_bonus,
    add_eps,
    add_lines,
    add_members,
    artifact,
)
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.companies import sets
from alphapulse.companies.eps_basis import one_basis
from alphapulse.companies.metrics import (
    EQUITY,
    OPERATING_PROFIT,
    PROFIT_AFTER_TAX,
    REVENUE,
    TOTAL_LIABILITY,
    Company,
    Holding,
    Missing,
    Statements,
)
from alphapulse.companies.scores import sector_companies
from alphapulse.dossier import page, red_flags
from alphapulse.dossier.red_flags import FlagInputs, FlagStatus
from alphapulse.dossier.valuation import DcfSettings, InvalidDossierSettingsError, implied_growth
from alphapulse.models import AuditLog, AuditorConcern, Instrument, PriceBar
from alphapulse.models.enums import (
    FundamentalLine,
    PerShareLine,
    Statement,
    StatementBasis,
    Timeframe,
)
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

IT_SET = """
metrics:
  - {id: operating_margin, weight: 2, min_years: 1, source: test}
  - {id: liabilities_to_equity, weight: 1, min_years: 1, source: test}
  - {id: eps_cagr_3y, weight: 1, min_years: 4, source: test}
  - {id: ebit_margin, tier: B, label: EBIT margin, weight: 2, min_years: 1, source: test}
"""
DEFAULT_SET = "metrics:\n  - {id: roe, weight: 1, min_years: 2, source: test}\n"
YEARS = (Y3, Y2, Y1, Y0)
# Month ends with a close: 31 May 2025 to 31 Oct 2026. 30 Apr 2025 has none, so every history
# starts at 31 May 2025.
FIRST_END = date(2025, 5, 31)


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


def each_year(*values: str) -> dict[date, str]:
    return dict(zip(YEARS, values, strict=True))


def books(margin: str | None, liabilities: str, profit: dict[date, str]) -> Lines:
    """Revenue and equity of 100, so margin is operating profit in percent."""
    lines: Lines = {
        REVENUE: each_year("100", "100", "100", "100"),
        NET_PROFIT: profit,
        PROFIT_AFTER_TAX: profit,
        EQUITY: {Y0: "100"},
        TOTAL_LIABILITY: {Y0: liabilities},
    }
    return lines if margin is None else {**lines, OPERATING_PROFIT: {Y0: margin}}


def month_ends(first: date, last: date) -> list[date]:
    found = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        found.append(date(year, month, calendar.monthrange(year, month)[1]))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return found


def add_closes(session: Session, instrument_id: int, closes: Mapping[date, str]) -> None:
    session.add_all(
        PriceBar(
            instrument_id=instrument_id,
            timeframe=Timeframe.DAY,
            starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
            open=Decimal(close),
            high=Decimal(close),
            low=Decimal(close),
            close=Decimal(close),
            volume=1000,
        )
        for day, close in closes.items()
    )
    session.flush()


# S1 earns 8, 9, 10 and 12 crore with EPS of the same rupees (10^7 shares every year). S2 and
# S3 earn 10 a year and their EPS halves in Mar 2026, as after a 1:1 bonus; only S2's bonus is
# stored. S4 to S6 earn 10 a year. Margins run 10 to 50, S6 has none.
PROFITS = {
    "S1": each_year("8", "9", "10", "12"),
    "S2": each_year("10", "10", "10", "10"),
    "S3": each_year("10", "10", "10", "10"),
    "S4": each_year("10", "10", "10", "10"),
    "S5": each_year("10", "10", "10", "10"),
    "S6": each_year("10", "10", "10", "10"),
}
BONUS_EPS = each_year("20", "20", "20", "10")
MARGINS = {"S1": "10", "S2": "20", "S3": "30", "S4": "40", "S5": "50", "S6": None}
CLOSES = {"S1": ("200", "240"), "S2": ("100", "100"), "S3": ("100", "100")}


def seed(session: Session, store: RawStore) -> dict[str, Instrument]:
    ids = add_members(session, store, ["it"] * 6)
    artifact_id = artifact(session, store)
    for n, instrument_id in enumerate(ids, start=1):
        symbol = f"S{n}"
        profit = PROFITS[symbol]
        add_lines(
            session,
            artifact_id,
            instrument_id,
            books(MARGINS[symbol], f"{n}00", profit),
            known_from=NOW - timedelta(days=1),
        )
        eps = BONUS_EPS if symbol in ("S2", "S3") else profit
        add_eps(
            session,
            artifact_id,
            instrument_id,
            {PerShareLine.EPS_BASIC: eps, PerShareLine.EPS_DILUTED: eps},
        )
        if symbol in CLOSES:
            month_close, now_close = CLOSES[symbol]
            closes = dict.fromkeys(month_ends(FIRST_END, date(2026, 10, 31)), month_close)
            add_closes(session, instrument_id, {**closes, date(2026, 11, 18): now_close})
    add_bonus(session, artifact_id, ids[1], date(2025, 9, 15))
    return {
        instrument.symbol or "": instrument
        for instrument in session.scalars(select(Instrument).where(Instrument.id.in_(ids)))
    }


@pytest.fixture
def seeded(session: Session, store: RawStore) -> dict[str, Instrument]:
    return seed(session, store)


def test_the_peer_view_shows_the_company_score_readers_numbers(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    found = page.dossier(session, seeded["S2"], now=NOW)
    sector = sector_companies(session, "it", NOW)
    (score,) = (c for c in sector.companies if c.symbol == "S2")

    assert found.peers.company == score
    assert found.peers.ranked == sum(c.composite is not None for c in sector.companies)
    by_id = {metric.spread.entry.id: metric for metric in found.peers.metrics}
    assert list(by_id) == [entry.id for entry in sector.metric_set.entries]
    for metric_id, metric in by_id.items():
        assert metric.score == score.scores.get(metric_id)
    # Margins 10, 20, 30, 40 and 50: median 30, and S2's 20 is 4th, higher being better.
    margin = by_id["operating_margin"]
    assert (margin.median, margin.rank, margin.spread.with_value) == (Decimal(30), 4, 5)
    assert margin.median == margin.spread.spread.center if margin.spread.spread else False
    # Liabilities to equity 1 to 6: median 3.5, and S2's 2 is 2nd, lower being better.
    leverage = by_id["liabilities_to_equity"]
    assert (leverage.median, leverage.rank) == (Decimal("3.5"), 2)
    # A Tier B KPI has no value, median or rank.
    kpi = by_id["ebit_margin"]
    assert (kpi.score, kpi.median, kpi.rank) == (None, None, None)


def test_a_company_without_a_value_has_no_rank_but_the_median_of_those_with_one(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    found = page.dossier(session, seeded["S6"], now=NOW)

    margin = next(m for m in found.peers.metrics if m.spread.entry.id == "operating_margin")
    assert margin.score is not None and margin.score.raw is None
    assert (margin.median, margin.rank) == (Decimal(30), None)


def test_pe_history_reads_each_years_eps_from_two_months_after_it_ends(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    worth = page.dossier(session, seeded["S1"], now=NOW).valuation

    # Today: the 18 Nov 2026 close of 240 over Mar 2026's EPS of 12.
    assert worth.price is not None and worth.price.day == date(2026, 11, 18)
    assert worth.eps is not None and (worth.eps.year, worth.eps.rupees) == (Y0, Decimal(12))
    assert (worth.pe, worth.earnings_yield) == (Decimal(20), Decimal(5))
    history = {month.month_end: month for month in worth.history}
    assert [m.month_end for m in worth.history] == month_ends(FIRST_END, date(2026, 10, 31))
    # Mar 2025's EPS of 10 is known from 31 May 2025 and Mar 2026's 12 from 31 May 2026.
    assert history[FIRST_END].eps.year == Y1
    assert (history[date(2026, 4, 30)].eps.year, history[date(2026, 4, 30)].pe) == (Y1, Decimal(20))
    may = history[date(2026, 5, 31)]
    assert (may.eps.year, may.pe, may.earnings_yield) == (Y0, Decimal("16.6667"), Decimal(6))
    # 12 months at a P/E of 20 and 6 at 16.6667; today's 20 is at or above all 18.
    assert worth.pe_standing is not None
    assert (worth.pe_standing.median, worth.pe_standing.percentile) == (Decimal(20), Decimal(100))
    assert worth.earnings_yield_standing is not None
    assert worth.earnings_yield_standing.median == Decimal(5)
    assert worth.earnings_yield_standing.percentile == Decimal("66.6667")
    assert (worth.history_missing, worth.note) == (None, None)


def test_a_stored_bonus_puts_the_history_on_todays_shares(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    worth = page.dossier(session, seeded["S2"], now=NOW).valuation

    # EPS of 20 before the 1:1 bonus is 10 on today's shares, so the P/E stays 100 / 10.
    assert {month.pe for month in worth.history} == {Decimal(10)}
    assert {month.eps.rupees for month in worth.history} == {Decimal(10)}
    assert worth.note == "Adjusted for 1:1 bonus, ex-date 15 Sep 2025"


def test_eps_not_on_one_share_basis_shows_no_history_and_says_why(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    worth = page.dossier(session, seeded["S3"], now=NOW).valuation

    assert worth.history == ()
    assert worth.history_missing is not None
    assert worth.history_missing.startswith(
        "EPS from Mar 2025 to Mar 2026 is not on one share basis"
    )
    assert "rise 2.00 times from Mar 2025 to Mar 2026" in worth.history_missing
    assert (worth.pe_standing, worth.earnings_yield_standing) == (None, None)
    # Today's P/E needs only today's EPS.
    assert worth.pe == Decimal(10)


def test_a_company_without_bars_has_no_valuation_and_says_why(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    worth = page.dossier(session, seeded["S4"], now=NOW).valuation

    assert worth.price is None
    assert worth.missing == "No daily bar is stored"
    assert worth.reverse_dcf.growth is None and worth.reverse_dcf.missing == worth.missing


def test_the_reverse_dcf_uses_the_saved_rates(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    dcf = page.dossier(session, seeded["S1"], now=NOW).valuation.reverse_dcf

    assert dcf.settings == DcfSettings(Decimal("12.00"), Decimal("5.00"))
    assert dcf.growth == implied_growth(Decimal(240), Decimal(12), DcfSettings())


DEFAULTS = DcfSettings()


@pytest.mark.parametrize(
    ("price", "eps", "growth"),
    [
        # 10 x Σ 1.12^-t for t 1 to 10 (56.5022) plus 10 x 1.12^-10 x 1.05 / 0.07 (48.2960) is
        # 104.7982 at no growth, and 104.8724 at 0.01%.
        ("104.79", "10", "0.00"),
        ("104.80", "10", "0.01"),
        # At 10% the price is 215.9537, at 9.99% 215.7958.
        ("215.95", "10", "10.00"),
        ("215.96", "10", "10.01"),
    ],
)
def test_the_reverse_dcf_finds_the_growth_the_price_assumes(
    price: str, eps: str, growth: str
) -> None:
    assert implied_growth(Decimal(price), Decimal(eps), DEFAULTS) == Decimal(growth)


@pytest.mark.parametrize(("eps", "shown"), [("0", "0.00"), ("-0.08000000", "-0.08")])
def test_the_reverse_dcf_needs_positive_eps(eps: str, shown: str) -> None:
    found = implied_growth(Decimal(100), Decimal(eps), DEFAULTS)

    assert found == Missing(f"EPS is ₹{shown}, and a reverse DCF needs positive earnings")


def test_the_reverse_dcf_says_when_the_growth_is_outside_what_it_searches() -> None:
    high = implied_growth(Decimal(1_000_000), Decimal(1), DEFAULTS)
    low = implied_growth(Decimal("0.01"), Decimal(10), DEFAULTS)

    assert high == Missing("the price needs EPS growth above 100% a year")
    assert low == Missing("the price is covered even with EPS falling 50% a year")


@pytest.mark.parametrize(
    ("rate", "terminal", "message"),
    [
        ("5", "5", r"discount rate \(5.00%\) must be above the terminal growth \(5.00%\)"),
        ("4", "5", "must be above the terminal growth"),
        ("31", "5", "discount rate '31' is not allowed"),
        ("12.345", "5", "discount rate '12.345' is not allowed"),
        ("12", "11", "terminal growth '11' is not allowed"),
        ("12", "-1", "terminal growth '-1' is not allowed"),
    ],
)
def test_dcf_settings_are_refused_outside_their_ranges(
    rate: str, terminal: str, message: str
) -> None:
    with pytest.raises(InvalidDossierSettingsError, match=message):
        DcfSettings.parse(discount_rate=rate, terminal_growth=terminal)


# Red flags, read from a company's stored statements and patterns.
def company(
    lines: Mapping[tuple[Statement, date, FundamentalLine], str] | None = None,
    promoters: Mapping[date, str] | None = None,
) -> Company:
    statements = (
        Missing("no two consecutive years with revenue and net profit")
        if lines is None
        else Statements(
            StatementBasis.CONSOLIDATED,
            Y0,
            4,
            {key: Decimal(value) for key, value in lines.items()},
            one_basis({}, {}, []),
        )
    )
    holding = (
        Missing("no shareholding pattern")
        if promoters is None
        else Holding(max(promoters), {month: Decimal(value) for month, value in promoters.items()})
    )
    return Company(1, statements, holding)


def flag(
    found: Company, rule: str, *, financial: bool = False, concern: AuditorConcern | None = None
) -> red_flags.Reading:
    flags = red_flags.flags(FlagInputs(found, financial, concern))
    return next(item.reading for item in flags if item.rule.id == rule)


PATTERNS = [
    date(2025, 9, 1),
    date(2025, 12, 1),
    date(2026, 3, 1),
    date(2026, 6, 1),
    date(2026, 9, 1),
]


@pytest.mark.parametrize(
    ("newest", "status"), [("49.00", FlagStatus.RAISED), ("49.01", FlagStatus.CLEAR)]
)
def test_promoter_holding_falling_by_a_point_over_the_latest_four_patterns(
    newest: str, status: FlagStatus
) -> None:
    # Sep 2025's 60% is a fifth pattern and is not read.
    holding = dict(zip(PATTERNS, ["60", "50", "49.8", "49.5", newest], strict=True))

    reading = flag(company(promoters=holding), "promoter_falling")

    assert reading.status == status
    assert reading.detail.startswith(f"Promoters held 50.00% in Dec 2025 and {newest}% in Sep 2026")
    assert ("a change of -1.00 percentage points" in reading.detail) == (newest == "49.00")


def test_promoter_holding_needs_two_patterns() -> None:
    assert flag(company(promoters={PATTERNS[-1]: "50"}), "promoter_falling") == red_flags.Reading(
        FlagStatus.NO_DATA, "Only one shareholding pattern is stored (Sep 2026)."
    )
    assert flag(company(), "promoter_falling").status == FlagStatus.NO_DATA


def cash_flows(
    changes: tuple[str, str], incomes: tuple[str, str] = ("100", "100")
) -> dict[tuple[Statement, date, FundamentalLine], str]:
    return {
        **{
            (Statement.CASH_FLOW, year, FundamentalLine.CHANGE_IN_WC): v
            for year, v in zip((Y0, Y1), changes, strict=True)
        },
        **{
            (Statement.CASH_FLOW, year, FundamentalLine.INCOME_BEFORE_WC_CHANGES): v
            for year, v in zip((Y0, Y1), incomes, strict=True)
        },
    }


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        (("-21", "-21"), FlagStatus.RAISED),
        (("-21", "-20"), FlagStatus.CLEAR),
        (("-50", "5"), FlagStatus.CLEAR),
    ],
)
def test_working_capital_absorbing_over_a_fifth_of_income_in_both_years(
    changes: tuple[str, str], status: FlagStatus
) -> None:
    assert flag(company(cash_flows(changes)), "working_capital_absorbing").status == status


def test_working_capital_cannot_be_judged_without_its_lines_or_positive_income() -> None:
    missing = {k: v for k, v in cash_flows(("-30", "-30")).items() if k[1] != Y1}
    assert flag(company(missing), "working_capital_absorbing") == red_flags.Reading(
        FlagStatus.NO_DATA, "Cannot judge: no change in wc for Mar 2025."
    )
    negative = cash_flows(("-30", "-30"), ("100", "-5"))
    assert flag(company(negative), "working_capital_absorbing").detail == (
        "Cannot judge: income before working capital changes is not positive in Mar 2025."
    )


def growth_books(
    assets_now: str, revenue_now: str, cash: tuple[str | None, str | None] = (None, None)
) -> dict[tuple[Statement, date, FundamentalLine], str]:
    """Current assets and revenue of 100 in Mar 2024, and cash at the end of each year if given."""
    books = {
        (Statement.BALANCE_SHEET, Y2, FundamentalLine.CURRENT_ASSETS): "100",
        (Statement.BALANCE_SHEET, Y0, FundamentalLine.CURRENT_ASSETS): assets_now,
        (Statement.INCOME, Y2, FundamentalLine.REVENUE): "100",
        (Statement.INCOME, Y0, FundamentalLine.REVENUE): revenue_now,
    }
    for year, held in zip((Y2, Y0), cash, strict=True):
        if held is not None:
            books[(Statement.CASH_FLOW, year, FundamentalLine.CASH_END_OF_YEAR)] = held
    return books


@pytest.mark.parametrize(
    ("revenue", "status", "gap"),
    [
        ("120", FlagStatus.RAISED, "+20.00%, a gap of +10.00"),
        ("120.01", FlagStatus.CLEAR, "+20.01%, a gap of +9.99"),
    ],
)
def test_current_assets_less_cash_outgrowing_revenue_by_ten_points_over_two_years(
    revenue: str, status: FlagStatus, gap: str
) -> None:
    # 100 less 20 of cash is 80, and 164 less 60 is 104: +30%, where all current assets grew 64%.
    books = growth_books("164", revenue, cash=("20", "60"))

    reading = flag(company(books), "current_assets_outgrowing")

    assert reading.status == status
    assert reading.detail == (
        "From Mar 2024 to Mar 2026 current assets less cash grew +30.00% and revenue "
        f"{gap} percentage points."
    )


def test_cash_piling_up_does_not_raise_the_current_assets_flag() -> None:
    reading = flag(
        company(growth_books("200", "110", cash=("10", "110"))), "current_assets_outgrowing"
    )

    assert reading.status == FlagStatus.CLEAR
    assert "current assets less cash grew 0.00%" in reading.detail


@pytest.mark.parametrize(
    ("cash", "lacking"),
    [
        ((None, "60"), "Mar 2024"),
        (("20", None), "Mar 2026"),
        ((None, None), "Mar 2024 or Mar 2026"),
    ],
)
def test_without_a_years_cash_both_years_read_current_assets_with_their_cash(
    cash: tuple[str | None, str | None], lacking: str
) -> None:
    reading = flag(company(growth_books("130", "120", cash=cash)), "current_assets_outgrowing")

    assert reading.status == FlagStatus.RAISED
    assert reading.detail == (
        "From Mar 2024 to Mar 2026 current assets grew +30.00% and revenue +20.00%, a gap of "
        f"+10.00 percentage points. No cash at the end of the year is stored for {lacking}, so "
        "this reads current assets with their cash."
    )


def test_current_assets_need_both_years_and_more_than_their_cash() -> None:
    lines = {
        k: v
        for k, v in growth_books("130", "120").items()
        if k[1] != Y2 or k[0] == Statement.INCOME
    }
    assert flag(company(lines), "current_assets_outgrowing") == red_flags.Reading(
        FlagStatus.NO_DATA, "Cannot judge: no current assets for Mar 2024."
    )
    all_cash = growth_books("130", "120", cash=("100", "60"))
    assert flag(company(all_cash), "current_assets_outgrowing") == red_flags.Reading(
        FlagStatus.NO_DATA, "Cannot judge: current assets less cash is not positive in Mar 2024."
    )


def test_statement_flags_do_not_apply_to_financials_or_without_statements() -> None:
    lines = {**cash_flows(("-30", "-30")), **growth_books("200", "100")}
    for rule in ("working_capital_absorbing", "current_assets_outgrowing"):
        assert flag(company(lines), rule).status == FlagStatus.RAISED
        assert flag(company(lines), rule, financial=True).status == FlagStatus.NOT_APPLICABLE
        assert flag(company(), rule).detail == (
            "No statements to read: no two consecutive years with revenue and net profit."
        )


def test_an_auditor_concern_raises_a_flag_with_its_reason() -> None:
    concern = AuditorConcern(instrument_id=1, reason="Qualified opinion on inventory.", set_at=NOW)

    assert flag(company(), "auditor_concern", concern=concern) == red_flags.Reading(
        FlagStatus.RAISED, "Set on 20 Nov 2026: Qualified opinion on inventory."
    )
    assert flag(company(), "auditor_concern").status == FlagStatus.CLEAR


def test_flags_without_a_source_are_named_as_not_built() -> None:
    flags = {
        item.rule.id: item.reading for item in red_flags.flags(FlagInputs(company(), False, None))
    }

    assert [rule for rule, reading in flags.items() if reading.status == FlagStatus.NOT_BUILT] == [
        "pledge",
        "related_party",
        "auditor_change",
    ]
    assert flags["pledge"].detail == "No data source: Upstox sends no pledge figure."


# Through the API.
@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        session.commit()
    clock = FakeClock(NOW)
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def audits(engine: Engine) -> list[tuple[str, Any, Any]]:
    with Session(engine) as session:
        return [
            (row.action, row.before, row.after)
            for row in session.scalars(select(AuditLog).where(AuditLog.action == "set_dossier"))
        ]


def test_the_dossier_route_sends_the_research_tab(client: TestClient) -> None:
    body = client.get(f"/api/dossier/{isin(1)}").json()

    assert (body["symbol"], body["sector_code"], body["bucket"], body["state"]) == (
        "S1",
        "it",
        "not_loaded",
        None,
    )
    assert body["close"] == {"day": "2026-11-18", "close": "240.00000000"}
    assert (body["valuation"]["pe"], body["valuation"]["reverse_dcf"]["discount_rate"]) == (
        "20.0000",
        "12.00",
    )
    assert len(body["valuation"]["history"]) == 18
    assert [flag["status"] for flag in body["red_flags"]][-3:] == ["not_built"] * 3
    assert body["peers"]["metrics"][0]["median"] == "30.0000"
    assert body["thesis"] is None


def test_an_unknown_isin_or_one_outside_the_list_is_not_found(client: TestClient) -> None:
    assert client.get("/api/dossier/INE999999999").status_code == 404


def test_dcf_settings_are_saved_audited_once_and_used(
    client: TestClient, clean_ops: Engine
) -> None:
    assert client.get("/api/dossier/settings").json() == {
        "discount_rate": "12.00",
        "terminal_growth": "5.00",
    }
    for _ in range(2):
        saved = client.put(
            "/api/dossier/settings", json={"discount_rate": "10", "terminal_growth": "4.5"}
        )
        assert saved.json() == {"discount_rate": "10.00", "terminal_growth": "4.50"}

    assert audits(clean_ops) == [
        (
            "set_dossier",
            {"discount_rate": "12.00", "terminal_growth": "5.00"},
            {"discount_rate": "10.00", "terminal_growth": "4.50"},
        )
    ]
    dcf = client.get(f"/api/dossier/{isin(1)}").json()["valuation"]["reverse_dcf"]
    expected = implied_growth(Decimal(240), Decimal(12), DcfSettings(Decimal(10), Decimal("4.5")))
    assert (dcf["discount_rate"], dcf["terminal_growth"], dcf["growth"]) == (
        "10.00",
        "4.50",
        f"{expected:f}",
    )


def test_refused_dcf_settings_change_nothing(client: TestClient, clean_ops: Engine) -> None:
    refused = client.put(
        "/api/dossier/settings", json={"discount_rate": "5", "terminal_growth": "5"}
    )

    assert refused.status_code == 422
    assert refused.json()["detail"].startswith("The discount rate (5.00%) must be above")
    assert audits(clean_ops) == []
    assert client.get("/api/dossier/settings").json()["discount_rate"] == "12.00"


def test_the_dossier_shows_the_candidate_state_and_thesis(client: TestClient) -> None:
    client.post("/api/candidates", json={"isin": isin(2)})
    client.put(f"/api/candidates/{isin(2)}/thesis", json={"why_company": "Cheap for its margins."})

    body = client.get(f"/api/dossier/{isin(2)}").json()

    assert body["state"] == "researching"
    assert body["thesis"]["why_company"] == "Cheap for its margins."
    assert body["thesis_updated_at"] is not None


def test_the_close_day_is_the_ist_session_whatever_the_server_zone(
    session: Session, seeded: dict[str, Instrument]
) -> None:
    session.execute(text("SET LOCAL TIME ZONE 'UTC'"))

    worth = page.dossier(session, seeded["S1"], now=NOW).valuation

    assert worth.price is not None and worth.price.day == date(2026, 11, 18)
