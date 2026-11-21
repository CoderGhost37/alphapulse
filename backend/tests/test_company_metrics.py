from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from company_seed import (
    EARLY,
    LATER,
    NET_PROFIT,
    NOW,
    Y0,
    Y1,
    Y2,
    Y3,
    ByMonth,
    Lines,
    add_bonus,
    add_eps,
    add_lines,
    add_members,
    add_promoters,
    artifact,
)
from sqlalchemy.orm import Session

from alphapulse.companies import metrics
from alphapulse.companies.metrics import (
    EQUITY,
    METRICS,
    OPERATING_CASH_FLOW,
    OPERATING_PROFIT,
    PROFIT_AFTER_TAX,
    REVENUE,
    TOTAL_ASSETS,
    TOTAL_LIABILITY,
    Missing,
    Reading,
)
from alphapulse.corporate_actions.importer import import_nse_file
from alphapulse.models.enums import PerShareLine, StatementBasis
from alphapulse.raw_store import RawStore

BASIC, DILUTED = PerShareLine.EPS_BASIC, PerShareLine.EPS_DILUTED
SEP_25, DEC_25, OCT_26 = date(2025, 9, 1), date(2025, 12, 1), date(2026, 10, 1)

# Revenue grows 10% a year from 1000 to 1331. Operating margin is 10% in Y-3 (100 / 1000) and
# 20% in Y (266.2 / 1331). Mean equity over Y and Y-1 is 1270.5 and mean assets 3811.5, so
# profit after tax of 254.1 is an ROE of 20% and an ROA of 6.6667%. Liabilities are twice
# equity. Operating cash flow over Y-2 to Y is 402.15 against operating profit of 536.2, 0.75.
STEADY: Lines = {
    REVENUE: {Y3: "1000", Y2: "1100", Y1: "1210", Y0: "1331"},
    NET_PROFIT: {Y1: "100", Y0: "120"},
    OPERATING_PROFIT: {Y3: "100", Y2: "130", Y1: "140", Y0: "266.2"},
    PROFIT_AFTER_TAX: {Y3: "100", Y2: "147", Y1: "201.6", Y0: "254.1"},
    EQUITY: {Y3: "1000", Y1: "1210", Y0: "1331"},
    TOTAL_ASSETS: {Y1: "3630", Y0: "3993"},
    TOTAL_LIABILITY: {Y0: "2662"},
    OPERATING_CASH_FLOW: {Y2: "100", Y1: "150", Y0: "152.15"},
}
# Diluted EPS grows 50% a year (8 to 27). Implied shares, profit after tax over basic EPS, go
# from 100 crore / 10 rupees (10 crore shares) through 10.5 and 11.2 to 254.1 / 21.175
# (12 crore), up 20%, and never 20% in one year.
STEADY_EPS: Mapping[PerShareLine, ByMonth] = {
    DILUTED: {Y3: "8", Y0: "27"},
    BASIC: {Y3: "10", Y2: "14", Y1: "18", Y0: "21.175"},
}
# The newest pattern is Oct 2026, so the one compared is the newest at or before Oct 2025.
STEADY_PROMOTERS: ByMonth = {SEP_25: "50.00", DEC_25: "51.00", OCT_26: "52.50"}

STEADY_VALUES = {
    "revenue_cagr_3y": Decimal("10.0000"),
    "eps_cagr_3y": Decimal("50.0000"),
    "roe": Decimal("20.0000"),
    "roa": Decimal("6.6667"),
    "operating_margin": Decimal("20.0000"),
    "operating_margin_trend": Decimal("10.0000"),
    "liabilities_to_equity": Decimal("2.0000"),
    "cash_conversion_3y": Decimal("0.7500"),
    "share_dilution_3y": Decimal("20.0000"),
    "promoter_change_4q": Decimal("2.5000"),
    "book_value_cagr_3y": Decimal("10.0000"),
}


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def with_lines(base: Lines, **changes: ByMonth) -> Lines:
    """`base` with whole lines replaced, by the metrics module's line names."""
    named = {getattr(metrics, name): values for name, values in changes.items()}
    return {**base, **named}


def seed_one(
    session: Session,
    store: RawStore,
    lines: Lines = STEADY,
    eps: Mapping[PerShareLine, ByMonth] = STEADY_EPS,
    promoters: ByMonth = STEADY_PROMOTERS,
) -> int:
    (instrument_id,) = add_members(session, store, ["it"])
    raw = artifact(session, store)
    add_lines(session, raw, instrument_id, lines)
    add_eps(session, raw, instrument_id, eps)
    add_promoters(session, raw, instrument_id, promoters)
    return instrument_id


def read_all(session: Session, instrument_id: int) -> dict[str, Reading]:
    (company,) = metrics.companies(session, [instrument_id], NOW)
    return {id: metric.read(company, metric.min_years) for id, metric in METRICS.items()}


def reason(reading: Reading) -> str:
    assert isinstance(reading, Missing), reading
    return reading.reason


def test_every_metric_follows_its_formula(session: Session, store: RawStore) -> None:
    instrument_id = seed_one(session, store)

    assert read_all(session, instrument_id) == STEADY_VALUES


def test_a_latest_year_older_than_18_months_makes_every_statement_metric_stale(
    session: Session, store: RawStore
) -> None:
    older = {
        line: {date(m.year - 1, 3, 1): v for m, v in values.items()}
        for line, values in STEADY.items()
    }
    instrument_id = seed_one(session, store, older)

    found = read_all(session, instrument_id)

    assert found["promoter_change_4q"] == Decimal("2.5000")
    stale = {id: reason(reading) for id, reading in found.items() if id != "promoter_change_4q"}
    assert len(stale) == len(METRICS) - 1
    assert all("Mar 2025" in text for text in stale.values()), stale


def test_bases_are_never_mixed_within_a_metric(session: Session, store: RawStore) -> None:
    # Consolidated has the newest year; its EPS and its equity for Y-1 were sent only standalone.
    consolidated = with_lines(STEADY, EQUITY={Y3: "1000", Y0: "1331"})
    (instrument_id,) = add_members(session, store, ["it"])
    raw = artifact(session, store)
    add_lines(session, raw, instrument_id, consolidated)
    add_lines(session, raw, instrument_id, {EQUITY: {Y1: "1210"}}, basis=StatementBasis.STANDALONE)
    add_eps(session, raw, instrument_id, STEADY_EPS, basis=StatementBasis.STANDALONE)

    found = read_all(session, instrument_id)

    assert "no equity for Mar 2025" in reason(found["roe"])
    assert "no diluted EPS for Mar 2026" in reason(found["eps_cagr_3y"])
    assert found["liabilities_to_equity"] == Decimal("2.0000")


def test_a_company_whose_consolidated_accounts_stopped_is_read_standalone(
    session: Session, store: RawStore
) -> None:
    (instrument_id,) = add_members(session, store, ["it"])
    raw = artifact(session, store)
    old = {
        REVENUE: {date(2010, 3, 1): "1", date(2009, 3, 1): "1"},
        NET_PROFIT: {date(2010, 3, 1): "1", date(2009, 3, 1): "1"},
    }
    add_lines(session, raw, instrument_id, old)
    add_lines(session, raw, instrument_id, STEADY, basis=StatementBasis.STANDALONE)

    assert read_all(session, instrument_id)["roe"] == Decimal("20.0000")


def test_a_restatement_known_after_the_moment_is_ignored(session: Session, store: RawStore) -> None:
    instrument_id = seed_one(session, store)
    raw = artifact(session, store)
    # Known at the moment itself: profit after tax of 381.15 is an ROE of 30%.
    add_lines(session, raw, instrument_id, {PROFIT_AFTER_TAX: {Y0: "381.15"}}, known_from=NOW)
    add_lines(session, raw, instrument_id, {EQUITY: {Y0: "9999"}}, known_from=LATER)

    found = read_all(session, instrument_id)

    assert found["roe"] == Decimal("30.0000")
    assert found["liabilities_to_equity"] == Decimal("2.0000")


@pytest.mark.parametrize(
    ("metric_id", "lines", "expected"),
    [
        (
            "revenue_cagr_3y",
            with_lines(STEADY, REVENUE={Y3: "-5", Y2: "1100", Y1: "1210", Y0: "1331"}),
            "revenue is not positive in both Mar 2023 and Mar 2026",
        ),
        (
            "revenue_cagr_3y",
            with_lines(STEADY, REVENUE={Y2: "1100", Y1: "1210", Y0: "1331"}),
            "needs 4 years of statements, has 3",
        ),
        (
            "roe",
            with_lines(STEADY, EQUITY={Y1: "-3000", Y0: "1331"}),
            "average equity is not positive",
        ),
        (
            "operating_margin",
            with_lines(STEADY, OPERATING_PROFIT={Y3: "100", Y2: "130", Y1: "140"}),
            "no operating profit for Mar 2026",
        ),
        (
            "liabilities_to_equity",
            with_lines(STEADY, EQUITY={Y3: "1000", Y1: "1210", Y0: "0"}),
            "equity is not positive",
        ),
        (
            "cash_conversion_3y",
            with_lines(STEADY, OPERATING_CASH_FLOW={Y2: "100", Y0: "152.15"}),
            "no operating cash flow for Mar 2025",
        ),
        (
            "cash_conversion_3y",
            with_lines(STEADY, OPERATING_PROFIT={Y3: "1", Y2: "-300", Y1: "-100", Y0: "266.2"}),
            "operating profit over the 3 years is not positive",
        ),
        (
            "share_dilution_3y",
            with_lines(STEADY, PROFIT_AFTER_TAX={Y3: "-1", Y0: "254.1"}),
            "profit after tax or basic EPS is not positive for Mar 2023",
        ),
    ],
)
def test_a_statement_metric_says_why_it_has_no_value(
    session: Session, store: RawStore, metric_id: str, lines: Lines, expected: str
) -> None:
    instrument_id = seed_one(session, store, lines)

    assert reason(read_all(session, instrument_id)[metric_id]) == expected


def test_eps_growth_needs_positive_eps_in_both_years(session: Session, store: RawStore) -> None:
    instrument_id = seed_one(session, store, eps={DILUTED: {Y3: "0", Y0: "27"}})

    assert "diluted EPS is not positive" in reason(read_all(session, instrument_id)["eps_cagr_3y"])


@pytest.mark.parametrize(
    ("promoters", "expected"),
    [
        ({DEC_25: "51.00", OCT_26: "52.50"}, "no shareholding pattern 12 months before Oct 2026"),
        (
            {date(2025, 3, 1): "50", date(2026, 3, 1): "52"},
            "the newest shareholding pattern, Mar 2026, is more than 6 months old",
        ),
        ({}, "no shareholding pattern"),
    ],
)
def test_promoter_change_says_why_it_has_no_value(
    session: Session, store: RawStore, promoters: ByMonth, expected: str
) -> None:
    instrument_id = seed_one(session, store, promoters=promoters)

    assert reason(read_all(session, instrument_id)["promoter_change_4q"]) == expected


def test_a_company_with_no_statements_has_no_statement_metric(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store, lines={})

    found = read_all(session, instrument_id)

    assert reason(found["roe"]) == "no two consecutive years with revenue and net profit"
    assert found["promoter_change_4q"] == Decimal("2.5000")


def test_a_set_can_ask_for_more_years_than_the_formula_reads(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store)
    (company,) = metrics.companies(session, [instrument_id], NOW)

    assert reason(METRICS["roe"].read(company, 5)) == "needs 5 years of statements, has 4"
    assert METRICS["roe"].read(company, 4) == Decimal("20.0000")


# HDFC AMC's EPS and profit as Upstox sent them on 20 Nov 2026: its 1:1 bonus (ex 26 Nov 2025)
# is in Mar 2026's EPS only, so implied shares double from Mar 2025 to Mar 2026.
BONUS_YEAR: Lines = with_lines(
    STEADY, PROFIT_AFTER_TAX={Y3: "1423.37", Y2: "1942.69", Y1: "2460.19", Y0: "2858.06"}
)
BONUS_EPS: Mapping[PerShareLine, ByMonth] = {
    line: {Y3: "66.72", Y2: "91.00", Y1: "115.16", Y0: "66.77"} for line in (BASIC, DILUTED)
}
EX_DATE = date(2025, 11, 26)
EPS_METRICS = ("eps_cagr_3y", "share_dilution_3y")


def eps_readings(session: Session, instrument_id: int) -> dict[str, object]:
    (company,) = metrics.companies(session, [instrument_id], NOW)
    found: dict[str, object] = {}
    for id in EPS_METRICS:
        found[id] = METRICS[id].read(company, METRICS[id].min_years)
        found[f"{id} note"] = METRICS[id].note(company)
    return found


def test_eps_across_a_bonus_no_stored_action_explains_has_no_value(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)

    found = eps_readings(session, instrument_id)

    expected = Missing(
        "implied shares (profit after tax ÷ basic EPS) rise 2.00 times from Mar 2025 to "
        "Mar 2026, as a bonus or split would, and no stored bonus or split explains it"
    )
    assert [found[id] for id in EPS_METRICS] == [expected, expected]


def test_a_stored_bonus_puts_older_eps_on_the_newest_years_share_basis(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)
    add_bonus(session, artifact(session, store), instrument_id, EX_DATE)

    found = eps_readings(session, instrument_id)

    note = "Adjusted for 1:1 bonus, ex-date 26 Nov 2025"
    assert found == {
        "eps_cagr_3y": Decimal("26.0236"),
        "eps_cagr_3y note": note,
        "share_dilution_3y": Decimal("0.3225"),
        "share_dilution_3y note": note,
    }


def test_a_bonus_known_only_after_the_moment_is_ignored(session: Session, store: RawStore) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)
    add_bonus(session, artifact(session, store), instrument_id, EX_DATE, known_from=LATER)

    assert isinstance(eps_readings(session, instrument_id)["eps_cagr_3y"], Missing)


def upload(session: Session, store: RawStore, purpose: str, ex_date: str) -> None:
    content = (
        '"SYMBOL","SERIES","PURPOSE","EX-DATE","RECORD DATE"\n'
        f'"S1","EQ","{purpose}","{ex_date}","{ex_date}"\n'
    ).encode()
    import_nse_file(session, store, file_name="CF-CA.csv", content=content, now=EARLY)


def test_a_bonus_from_an_uploaded_nse_file_reconciles_eps_as_upstoxs_would(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)
    upload(session, store, "Bonus 1:1", "26-Nov-2025")

    found = eps_readings(session, instrument_id)

    assert found["eps_cagr_3y"] == Decimal("26.0236")
    assert found["share_dilution_3y"] == Decimal("0.3225")
    assert found["eps_cagr_3y note"] == "Adjusted for 1:1 bonus, ex-date 26 Nov 2025"


def test_a_bonus_upstox_and_a_file_disagree_on_leaves_eps_without_a_value(
    session: Session, store: RawStore
) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)
    add_bonus(session, artifact(session, store), instrument_id, EX_DATE)
    upload(session, store, "Bonus 2:1", "26-Nov-2025")

    found = eps_readings(session, instrument_id)

    assert reason(found["eps_cagr_3y"]) == (  # type: ignore[arg-type]
        "Upstox lists a 1:1 bonus, ex-date 26 Nov 2025; an NSE file lists a 2:1 bonus, ex-date "
        "26 Nov 2025. They disagree, so none is used"
    )


def test_a_file_uploaded_after_the_moment_is_ignored(session: Session, store: RawStore) -> None:
    instrument_id = seed_one(session, store, BONUS_YEAR, BONUS_EPS)
    content = b'"SYMBOL","PURPOSE","EX-DATE"\n"S1","Bonus 1:1","26-Nov-2025"\n'
    import_nse_file(session, store, file_name="late.csv", content=content, now=LATER)

    assert isinstance(eps_readings(session, instrument_id)["eps_cagr_3y"], Missing)
