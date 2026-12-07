"""Every category text stored on 7 Dec 2026 joins one SEBI category key, or none."""

import pytest

from alphapulse.funds.categories import LABELS, SebiCategory, sebi_category

C = SebiCategory

# Every distinct scheme.category in the deployed database on 7 Dec 2026, and its key. A legacy
# text that names no SEBI category (before October 2017) has none, so its funds are withheld.
STORED = [
    ("Balanced", None),
    ("Children\u2019s Fund - Childrens' Fund", C.CHILDRENS),
    ("Debt Scheme - Banking and PSU Fund", C.BANKING_PSU),
    ("Debt Scheme - Corporate Bond Fund", C.CORPORATE_BOND),
    ("Debt Scheme - Credit Risk Fund", C.CREDIT_RISK),
    ("Debt Scheme - Dynamic Bond", C.DYNAMIC_BOND),
    ("Debt Scheme - Floater Fund", C.FLOATER),
    ("Debt Scheme - Gilt Fund", C.GILT),
    ("Debt Scheme - Liquid Fund", C.LIQUID),
    ("Debt Scheme - Long Duration Fund", C.LONG_DURATION),
    ("Debt Scheme - Low Duration Fund", C.LOW_DURATION),
    ("Debt Scheme - Medium Duration Fund", C.MEDIUM_DURATION),
    ("Debt Scheme - Medium to Long Duration Fund", C.MEDIUM_LONG_DURATION),
    ("Debt Scheme - Money Market Fund", C.MONEY_MARKET),
    ("Debt Scheme - Overnight Fund", C.OVERNIGHT),
    ("Debt Scheme - Short Duration Fund", C.SHORT_DURATION),
    ("Debt Scheme - Ultra Short Duration Fund", C.ULTRA_SHORT),
    ("ELSS", C.ELSS),
    ("Equity Scheme - Contra Fund", C.CONTRA),
    ("Equity Scheme - Dividend Yield Fund", C.DIVIDEND_YIELD),
    ("Equity Scheme - ELSS", C.ELSS),
    ("Equity Scheme - Flexi Cap Fund", C.FLEXI_CAP),
    ("Equity Scheme - Focused Fund", C.FOCUSED),
    ("Equity Scheme - Large & Mid Cap Fund", C.LARGE_MID_CAP),
    ("Equity Scheme - Large Cap Fund", C.LARGE_CAP),
    ("Equity Scheme - Mid Cap Fund", C.MID_CAP),
    ("Equity Scheme - Multi Cap Fund", C.MULTI_CAP),
    ("Equity Scheme - Sectoral/ Thematic", C.SECTORAL_THEMATIC),
    ("Equity Scheme - Small Cap Fund", C.SMALL_CAP),
    ("Equity Scheme - Value Fund", C.VALUE),
    ("Equity Schemes - Contra Fund", C.CONTRA),
    ("Equity Schemes - Dividend Yield Fund", C.DIVIDEND_YIELD),
    ("Equity Schemes - ELSS- Tax Saver Fund", C.ELSS),
    ("Equity Schemes - Flexi Cap Fund", C.FLEXI_CAP),
    ("Equity Schemes - Focused Fund", C.FOCUSED),
    ("Equity Schemes - Large & Mid Cap Fund", C.LARGE_MID_CAP),
    ("Equity Schemes - Large Cap Fund", C.LARGE_CAP),
    ("Equity Schemes - Mid Cap Fund", C.MID_CAP),
    ("Equity Schemes - Multi Cap Fund", C.MULTI_CAP),
    ("Equity Schemes - Sectoral Fund", C.SECTORAL_THEMATIC),
    ("Equity Schemes - Small Cap Fund", C.SMALL_CAP),
    ("Equity Schemes - Thematic Fund", C.SECTORAL_THEMATIC),
    ("Equity Schemes - Value Fund", C.VALUE),
    ("Exchange Traded Funds (ETFs) - Debt ETF", C.ETF),
    ("Exchange Traded Funds (ETFs) - ETFs investing overseas", C.ETF),
    ("Exchange Traded Funds (ETFs) - Equity ETF", C.ETF),
    ("Exchange Traded Funds (ETFs) - Gold ETF", C.ETF),
    ("Exchange Traded Funds (ETFs) - Hybrid ETF", C.ETF),
    ("Exchange Traded Funds (ETFs) - Other ETF", C.ETF),
    ("Exchange Traded Funds (ETFs) - Silver ETF", C.ETF),
    ("Floating Rate", None),
    ("Fund of Funds - Overseas", C.FOF_OVERSEAS),
    ("Fund of Funds Scheme (Domestic) - Fund of Funds Scheme (Domestic)", C.FOF_DOMESTIC),
    ("GOLD ETFs", C.ETF),
    ("Gilt", None),
    ("Growth", None),
    ("Hybrid Scheme - Aggressive Hybrid Fund", C.AGGRESSIVE_HYBRID),
    ("Hybrid Scheme - Arbitrage Fund", C.ARBITRAGE),
    ("Hybrid Scheme - Balanced Hybrid Fund", C.BALANCED_HYBRID),
    ("Hybrid Scheme - Conservative Hybrid Fund", C.CONSERVATIVE_HYBRID),
    ("Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage", C.BALANCED_ADVANTAGE),
    ("Hybrid Scheme - Equity Savings", C.EQUITY_SAVINGS),
    ("Hybrid Scheme - Multi Asset Allocation", C.MULTI_ASSET),
    ("Hybrid Schemes - Aggressive Hybrid Fund", C.AGGRESSIVE_HYBRID),
    ("Hybrid Schemes - Arbitrage Fund", C.ARBITRAGE),
    ("Hybrid Schemes - Balanced Advantage Fund/ Dynamic Asset Allocation", C.BALANCED_ADVANTAGE),
    ("Hybrid Schemes - Balanced Hybrid Fund", C.BALANCED_HYBRID),
    ("Hybrid Schemes - Conservative Hybrid Fund", C.CONSERVATIVE_HYBRID),
    ("Hybrid Schemes - Equity Savings Fund", C.EQUITY_SAVINGS),
    ("Hybrid Schemes - Multi Asset Allocation Fund", C.MULTI_ASSET),
    ("Income", None),
    ("Income/Debt Oriented Schemes - 10-year Constant Maturity Gilt Fund", C.GILT_10Y),
    ("Income/Debt Oriented Schemes - Banking and PSU Debt Fund", C.BANKING_PSU),
    ("Income/Debt Oriented Schemes - Corporate Bond Fund", C.CORPORATE_BOND),
    ("Income/Debt Oriented Schemes - Credit Risk Fund", C.CREDIT_RISK),
    ("Income/Debt Oriented Schemes - Dynamic Term Fund", C.DYNAMIC_BOND),
    ("Income/Debt Oriented Schemes - Fixed Term Plan", C.FIXED_TERM),
    ("Income/Debt Oriented Schemes - Floating Interest Rates Fund", C.FLOATER),
    ("Income/Debt Oriented Schemes - Gilt Fund", C.GILT),
    ("Income/Debt Oriented Schemes - Liquid Fund", C.LIQUID),
    ("Income/Debt Oriented Schemes - Long Term Fund", C.LONG_DURATION),
    ("Income/Debt Oriented Schemes - Medium Term Fund", C.MEDIUM_DURATION),
    ("Income/Debt Oriented Schemes - Medium to Long Term Fund", C.MEDIUM_LONG_DURATION),
    ("Income/Debt Oriented Schemes - Money Market Fund", C.MONEY_MARKET),
    ("Income/Debt Oriented Schemes - Overnight Fund", C.OVERNIGHT),
    ("Income/Debt Oriented Schemes - Sectoral Fund", C.DEBT_SECTORAL),
    ("Income/Debt Oriented Schemes - Short Term Fund", C.SHORT_DURATION),
    ("Income/Debt Oriented Schemes - Ultra Short Term Fund", C.ULTRA_SHORT),
    ("Income/Debt Oriented Schemes - Ultra Short to Short Term Fund", C.LOW_DURATION),
    ("Index Funds - Debt Funds", C.INDEX_FUND),
    ("Index Funds - Equity Funds", C.INDEX_FUND),
    ("Index Funds - Hybrid Fund", C.INDEX_FUND),
    ("Life Cycle Funds - Life Cycle Fund with Maturity of 10 Years", C.LIFE_CYCLE),
    ("Life Cycle Funds - Life Cycle Fund with Maturity of 15 Years", C.LIFE_CYCLE),
    ("Life Cycle Funds - Life Cycle Fund with Maturity of 30 Years", C.LIFE_CYCLE),
    ("Life Cycle Funds - Life Cycle Fund with Maturity of 5 Years", C.LIFE_CYCLE),
    ("Liquid", None),
    ("Money Market", None),
    ("Other ETFs", C.ETF),
    ("Other Scheme - FoF Domestic", C.FOF_DOMESTIC),
    ("Other Scheme - FoF Overseas", C.FOF_OVERSEAS),
    ("Other Scheme - Gold ETF", C.ETF),
    ("Other Scheme - Index Funds", C.INDEX_FUND),
    ("Other Scheme - Other ETFs", C.ETF),
    ("Overseas Fund of Funds - Fund of Funds investing overseas", C.FOF_OVERSEAS),
    ("Solution Oriented Scheme - Children\u2019s Fund", C.CHILDRENS),
    ("Solution Oriented Scheme - Retirement Fund", C.RETIREMENT),
    ("Solution Oriented Schemes ** - Retirement Fund", C.RETIREMENT),
]


@pytest.mark.parametrize(("text", "key"), STORED)
def test_every_stored_text_has_its_key(text: str, key: SebiCategory | None) -> None:
    assert sebi_category(text) is key


def test_the_list_is_every_stored_text() -> None:
    assert len(STORED) == 108
    assert len({text for text, _ in STORED}) == 108


@pytest.mark.parametrize("text", [None, "", "   ", "Equity Scheme - Something New"])
def test_no_text_or_an_unknown_one_has_no_key(text: str | None) -> None:
    assert sebi_category(text) is None


def test_case_spacing_and_apostrophes_do_not_matter() -> None:
    assert sebi_category("equity scheme -   small cap fund") is C.SMALL_CAP
    assert sebi_category("Solution Oriented Scheme - Children's Fund") is C.CHILDRENS


def test_old_and_new_names_join_one_key() -> None:
    # SEBI's circular of 26 Feb 2026 renamed the duration bands without moving them.
    assert sebi_category("Debt Scheme - Low Duration Fund") is C.LOW_DURATION
    assert "Ultra Short to Short Term" in LABELS[C.LOW_DURATION]


def test_every_key_has_a_label() -> None:
    assert set(LABELS) == set(SebiCategory)
