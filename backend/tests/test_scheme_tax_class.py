from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_amfi_nav import SCHEMES_IN_FIXTURE, FakeAmfi, Harness

from alphapulse.models import AuditLog, Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemeTaxClass
from alphapulse.tax.schemes import (
    DECIDED,
    classify,
    classify_schemes,
    clear_override,
    scheme_class,
    set_override,
)

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
# Every category in the 14,433 AMFI schemes stored on the VPS (NAVs to 16 Nov 2026), each with
# the class its SEBI category settles, or needs review.
STORED_CATEGORIES = (
    (Path(__file__).parent / "fixtures" / "amfi" / "categories.txt").read_text().splitlines()
)

EQUITY = {
    "ELSS",
    "Equity Scheme - Contra Fund",
    "Equity Scheme - Dividend Yield Fund",
    "Equity Scheme - ELSS",
    "Equity Scheme - Flexi Cap Fund",
    "Equity Scheme - Focused Fund",
    "Equity Scheme - Large & Mid Cap Fund",
    "Equity Scheme - Large Cap Fund",
    "Equity Scheme - Mid Cap Fund",
    "Equity Scheme - Multi Cap Fund",
    "Equity Scheme - Sectoral/ Thematic",
    "Equity Scheme - Small Cap Fund",
    "Equity Scheme - Value Fund",
    "Equity Schemes - Contra Fund",
    "Equity Schemes - Dividend Yield Fund",
    "Equity Schemes - ELSS- Tax Saver Fund",
    "Equity Schemes - Flexi Cap Fund",
    "Equity Schemes - Focused Fund",
    "Equity Schemes - Large & Mid Cap Fund",
    "Equity Schemes - Large Cap Fund",
    "Equity Schemes - Mid Cap Fund",
    "Equity Schemes - Multi Cap Fund",
    "Equity Schemes - Sectoral Fund",
    "Equity Schemes - Small Cap Fund",
    "Equity Schemes - Thematic Fund",
    "Equity Schemes - Value Fund",
    "Exchange Traded Funds (ETFs) - Equity ETF",
    "Index Funds - Equity Funds",
}
GOLD_SILVER = {
    "Exchange Traded Funds (ETFs) - Gold ETF",
    "Exchange Traded Funds (ETFs) - Silver ETF",
    "Other Scheme - Gold ETF",
}
DEBT = {
    "Debt Scheme - Banking and PSU Fund",
    "Debt Scheme - Corporate Bond Fund",
    "Debt Scheme - Credit Risk Fund",
    "Debt Scheme - Dynamic Bond",
    "Debt Scheme - Gilt Fund",
    "Debt Scheme - Liquid Fund",
    "Debt Scheme - Long Duration Fund",
    "Debt Scheme - Low Duration Fund",
    "Debt Scheme - Medium Duration Fund",
    "Debt Scheme - Medium to Long Duration Fund",
    "Debt Scheme - Money Market Fund",
    "Debt Scheme - Overnight Fund",
    "Debt Scheme - Short Duration Fund",
    "Debt Scheme - Ultra Short Duration Fund",
    "Exchange Traded Funds (ETFs) - Debt ETF",
    "Gilt",
    "Income/Debt Oriented Schemes - 10-year Constant Maturity Gilt Fund",
    "Income/Debt Oriented Schemes - Banking and PSU Debt Fund",
    "Income/Debt Oriented Schemes - Corporate Bond Fund",
    "Income/Debt Oriented Schemes - Credit Risk Fund",
    "Income/Debt Oriented Schemes - Dynamic Term Fund",
    "Income/Debt Oriented Schemes - Fixed Term Plan",
    "Income/Debt Oriented Schemes - Floating Interest Rates Fund",
    "Income/Debt Oriented Schemes - Gilt Fund",
    "Income/Debt Oriented Schemes - Liquid Fund",
    "Income/Debt Oriented Schemes - Long Term Fund",
    "Income/Debt Oriented Schemes - Medium Term Fund",
    "Income/Debt Oriented Schemes - Medium to Long Term Fund",
    "Income/Debt Oriented Schemes - Money Market Fund",
    "Income/Debt Oriented Schemes - Overnight Fund",
    "Income/Debt Oriented Schemes - Sectoral Fund",
    "Income/Debt Oriented Schemes - Short Term Fund",
    "Income/Debt Oriented Schemes - Ultra Short Term Fund",
    "Income/Debt Oriented Schemes - Ultra Short to Short Term Fund",
    "Index Funds - Debt Funds",
}
REVIEW = {
    "Children’s Fund - Childrens' Fund",  # noqa: RUF001
    "Exchange Traded Funds (ETFs) - ETFs investing overseas",
    "Exchange Traded Funds (ETFs) - Hybrid ETF",
    "Exchange Traded Funds (ETFs) - Other ETF",
    "Fund of Funds Scheme (Domestic) - Fund of Funds Scheme (Domestic)",
    "Growth",
    "Hybrid Scheme - Aggressive Hybrid Fund",
    "Hybrid Scheme - Arbitrage Fund",
    "Hybrid Scheme - Balanced Hybrid Fund",
    "Hybrid Scheme - Conservative Hybrid Fund",
    "Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage",
    "Hybrid Scheme - Equity Savings",
    "Hybrid Scheme - Multi Asset Allocation",
    "Hybrid Schemes - Aggressive Hybrid Fund",
    "Hybrid Schemes - Arbitrage Fund",
    "Hybrid Schemes - Balanced Advantage Fund/ Dynamic Asset Allocation",
    "Hybrid Schemes - Balanced Hybrid Fund",
    "Hybrid Schemes - Conservative Hybrid Fund",
    "Hybrid Schemes - Equity Savings Fund",
    "Hybrid Schemes - Multi Asset Allocation Fund",
    "Income",
    "Index Funds - Hybrid Fund",
    "Life Cycle Funds - Life Cycle Fund with Maturity of 10 Years",
    "Life Cycle Funds - Life Cycle Fund with Maturity of 15 Years",
    "Life Cycle Funds - Life Cycle Fund with Maturity of 30 Years",
    "Life Cycle Funds - Life Cycle Fund with Maturity of 5 Years",
    "Other Scheme - FoF Domestic",
    "Other Scheme - FoF Overseas",
    "Other Scheme - Index Funds",
    "Other Scheme - Other ETFs",
    "Overseas Fund of Funds - Fund of Funds investing overseas",
    "Solution Oriented Scheme - Children’s Fund",  # noqa: RUF001
    "Solution Oriented Scheme - Retirement Fund",
    "Solution Oriented Schemes ** - Retirement Fund",
}


def test_every_stored_category_has_the_class_the_plan_gives_it() -> None:
    assert set(STORED_CATEGORIES) == EQUITY | DEBT | GOLD_SILVER | REVIEW
    for category in STORED_CATEGORIES:
        found = classify(category)
        expected = (
            SchemeTaxClass.EQUITY_ORIENTED_FUND
            if category in EQUITY
            else SchemeTaxClass.SPECIFIED_DEBT_FUND
            if category in DEBT
            else SchemeTaxClass.GOLD_SILVER_ETF
            if category in GOLD_SILVER
            else SchemeTaxClass.NEEDS_REVIEW
        )
        assert found.tax_class is expected, category
        assert found.reason
        assert (found.lock_in_months == 36) == ("ELSS" in category), category


@pytest.mark.parametrize("category", [None, "", "  ", "Something AMFI adds next year"])
def test_a_missing_or_unknown_category_needs_review(category: str | None) -> None:
    assert classify(category).tax_class is SchemeTaxClass.NEEDS_REVIEW


def add(session: Session, code: int, name: str, category: str) -> Scheme:
    scheme = Scheme(amfi_code=code, name=name, amc="AMC", category=category)
    session.add(scheme)
    session.flush()
    return scheme


def stored(session: Session, scheme: Scheme) -> SchemeTaxClassification:
    return session.get_one(SchemeTaxClassification, scheme.id)


def test_the_class_comes_from_the_category_never_the_name(session: Session) -> None:
    gold_named = add(session, 1, "Gold Debt Liquid Hybrid Fund", "Equity Scheme - Large Cap Fund")
    equity_named = add(session, 2, "Bluechip Equity Fund", "Hybrid Scheme - Equity Savings")

    classify_schemes(session, now=NOW)

    assert stored(session, gold_named).derived_class is SchemeTaxClass.EQUITY_ORIENTED_FUND
    assert stored(session, equity_named).derived_class is SchemeTaxClass.NEEDS_REVIEW
    assert stored(session, equity_named).basis == "Hybrid Scheme - Equity Savings"


def test_classifying_again_writes_only_what_changed_and_keeps_overrides(session: Session) -> None:
    liquid = add(session, 1, "A liquid fund", "Debt Scheme - Liquid Fund")
    hybrid = add(session, 2, "A hybrid", "Hybrid Scheme - Aggressive Hybrid Fund")
    assert classify_schemes(session, now=NOW) == 2
    set_override(session, 2, SchemeTaxClass.OTHER_FUND_UNLISTED, "Factsheet: 40% equity", now=NOW)

    assert classify_schemes(session, now=NOW + timedelta(days=1)) == 0
    liquid.category = "Debt Scheme - Overnight Fund"
    hybrid.category = "Hybrid Scheme - Balanced Hybrid Fund"
    session.flush()
    assert classify_schemes(session, now=NOW + timedelta(days=2)) == 2

    assert stored(session, liquid).basis == "Debt Scheme - Overnight Fund"
    moved = scheme_class(session, 2)
    assert moved.basis == "Hybrid Scheme - Balanced Hybrid Fund"
    assert moved.tax_class is SchemeTaxClass.OTHER_FUND_UNLISTED
    assert moved.override_reason == "Factsheet: 40% equity"


def test_the_amfi_nav_job_classifies_every_scheme_it_stores(
    clean_ops: Engine, tmp_path: Path
) -> None:
    result = Harness(clean_ops, tmp_path, FakeAmfi()).run()

    assert result.error is None
    with Session(clean_ops) as session:
        schemes = session.scalars(select(Scheme)).all()
        classes = {row.scheme_id: row for row in session.scalars(select(SchemeTaxClassification))}
        assert len(schemes) == SCHEMES_IN_FIXTURE
        for scheme in schemes:
            assert classes[scheme.id].basis == (scheme.category or "")
            assert classes[scheme.id].derived_class is classify(scheme.category).tax_class


ABROAD_THEMATIC = "Equity Schemes - Thematic Fund"


def decisions(session: Session) -> list[AuditLog]:
    return list(
        session.scalars(select(AuditLog).where(AuditLog.action == "decide_scheme_tax_class"))
    )


def test_the_decided_schemes_are_the_ones_that_invest_abroad_under_an_equity_category() -> None:
    assert len(DECIDED) == 27
    by_class = {code: tax_class for code, (tax_class, _) in DECIDED.items()}
    assert by_class[149169] is SchemeTaxClass.OTHER_FUND_LISTED  # Mirae Asset S&P 500 Top 50 ETF
    assert {by_class[code] for code in DECIDED if code != 149169} == {
        SchemeTaxClass.OTHER_FUND_UNLISTED
    }
    for _, reason in DECIDED.values():
        assert reason.startswith("Decided on 21 Nov 2026 by the coordinator")
        assert len(reason) <= 500


def test_a_decided_class_is_set_once_as_an_override_and_audited(session: Session) -> None:
    japan = add(session, 130860, "Nippon India Japan Equity Fund", ABROAD_THEMATIC)
    etf = add(
        session,
        149169,
        "Mirae Asset S&P 500 Top 50 ETF",
        "Exchange Traded Funds (ETFs) - Equity ETF",
    )
    local = add(session, 1, "A thematic fund", ABROAD_THEMATIC)

    assert classify_schemes(session, now=NOW) == 3 + 2

    found = scheme_class(session, 130860)
    assert (found.derived_class, found.tax_class) == (
        SchemeTaxClass.EQUITY_ORIENTED_FUND,
        SchemeTaxClass.OTHER_FUND_UNLISTED,
    )
    assert found.override_reason is not None and "invests abroad" in found.override_reason
    assert scheme_class(session, 149169).tax_class is SchemeTaxClass.OTHER_FUND_LISTED
    assert stored(session, local).override_class is None
    entries = {entry.entity_id: entry for entry in decisions(session)}
    assert set(entries) == {"130860", "149169"}
    entry = entries["130860"]
    assert (entry.actor, entry.entity_type) == ("coordinator", "scheme_tax_class")
    assert entry.before is not None and entry.before["override_class"] is None
    assert entry.after is not None
    assert (entry.after["override_class"], entry.after["decided_on"], entry.after["applied"]) == (
        "other_fund_unlisted",
        "2026-11-21",
        True,
    )
    assert stored(session, japan).overridden_at == NOW and stored(session, etf).override_class

    # Classifying again sets nothing more.
    assert classify_schemes(session, now=NOW + timedelta(days=1)) == 0
    assert len(decisions(session)) == 2


def test_kushagra_can_clear_or_change_a_decided_class_and_it_stays_so(session: Session) -> None:
    add(session, 130860, "Nippon India Japan Equity Fund", ABROAD_THEMATIC)
    add(session, 134922, "Nippon India US Equity Opportunities Fund", ABROAD_THEMATIC)
    classify_schemes(session, now=NOW)

    clear_override(session, 130860, now=NOW)
    set_override(session, 134922, SchemeTaxClass.OTHER_FUND_LISTED, "My own reading.", now=NOW)
    assert classify_schemes(session, now=NOW + timedelta(days=1)) == 0

    assert scheme_class(session, 130860).tax_class is SchemeTaxClass.EQUITY_ORIENTED_FUND
    assert scheme_class(session, 134922).override_reason == "My own reading."


def test_a_decision_never_replaces_an_override_kushagra_set_first(session: Session) -> None:
    japan = add(session, 130860, "Nippon India Japan Equity Fund", ABROAD_THEMATIC)
    session.add(
        SchemeTaxClassification(
            scheme_id=japan.id,
            derived_class=SchemeTaxClass.EQUITY_ORIENTED_FUND,
            basis=ABROAD_THEMATIC,
            derived_reason="An equity scheme.",
            classified_at=NOW,
            override_class=SchemeTaxClass.OTHER_FUND_LISTED,
            override_reason="Set before.",
            overridden_at=NOW,
        )
    )
    session.flush()

    assert classify_schemes(session, now=NOW + timedelta(days=1)) == 0

    assert scheme_class(session, 130860).override_reason == "Set before."
    (entry,) = decisions(session)
    assert entry.after is not None and entry.after["applied"] is False
