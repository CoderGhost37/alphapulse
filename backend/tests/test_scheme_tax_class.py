from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_amfi_nav import SCHEMES_IN_FIXTURE, FakeAmfi, Harness

from alphapulse.models import Scheme, SchemeTaxClassification
from alphapulse.models.enums import SchemeTaxClass
from alphapulse.tax.schemes import classify, classify_schemes, scheme_class, set_override

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
# Every category in the 14,433 AMFI schemes stored on the VPS (NAVs to 16 Nov 2026).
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
    "Hybrid Scheme - Arbitrage Fund",
    "Hybrid Schemes - Arbitrage Fund",
    "Index Funds - Equity Funds",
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
    "Exchange Traded Funds (ETFs) - Gold ETF",
    "Exchange Traded Funds (ETFs) - Hybrid ETF",
    "Exchange Traded Funds (ETFs) - Other ETF",
    "Exchange Traded Funds (ETFs) - Silver ETF",
    "Fund of Funds Scheme (Domestic) - Fund of Funds Scheme (Domestic)",
    "Growth",
    "Hybrid Scheme - Aggressive Hybrid Fund",
    "Hybrid Scheme - Balanced Hybrid Fund",
    "Hybrid Scheme - Conservative Hybrid Fund",
    "Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage",
    "Hybrid Scheme - Equity Savings",
    "Hybrid Scheme - Multi Asset Allocation",
    "Hybrid Schemes - Aggressive Hybrid Fund",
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
    "Other Scheme - Gold ETF",
    "Other Scheme - Index Funds",
    "Other Scheme - Other ETFs",
    "Overseas Fund of Funds - Fund of Funds investing overseas",
    "Solution Oriented Scheme - Children’s Fund",  # noqa: RUF001
    "Solution Oriented Scheme - Retirement Fund",
    "Solution Oriented Schemes ** - Retirement Fund",
}


def test_every_stored_category_has_the_class_the_plan_gives_it() -> None:
    assert set(STORED_CATEGORIES) == EQUITY | DEBT | REVIEW
    for category in STORED_CATEGORIES:
        found = classify(category)
        expected = (
            SchemeTaxClass.EQUITY_ORIENTED_FUND
            if category in EQUITY
            else SchemeTaxClass.SPECIFIED_DEBT_FUND
            if category in DEBT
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
