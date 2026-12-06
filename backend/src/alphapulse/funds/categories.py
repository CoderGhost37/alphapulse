"""The category a scheme is compared within.

`peer_category` is the fund explorer's key. AMFI's NAV file spells one SEBI category two ways,
by AMC: "Equity Scheme - Flexi Cap Fund" and "Equity Schemes - Flexi Cap Fund", and likewise for
hybrid schemes. Dropping the plural of the group and ignoring case and spacing joins those.
Categories named differently stay apart there.

`sebi_category` is the fund rule's key, which also joins SEBI's renaming of 26 Feb 2026
(circular HO/24/13/15(2)2026-IMD-RAC4/I/5764/2026, "Categorization and Rationalization of Mutual
Fund Schemes"). AMCs had six months to move, so the stored texts mix the 2017 and 2026 names of
one category. The circular keeps each 2017 debt category's Macaulay duration band under a new
name and states no other mapping, and AMCs renaming a scheme say so in its name, as "Sundaram
Ultra Short to Short Term Fund (Formerly Known as Sundaram Low Duration Fund)" does:

| 2017 name                | 2026 name                     | Band            |
|--------------------------|-------------------------------|-----------------|
| Ultra Short Duration     | Ultra Short Term              | 3 to 6 months   |
| Low Duration             | Ultra Short to Short Term     | 6 to 12 months  |
| Short Duration           | Short Term                    | 1 to 3 years    |
| Medium Duration          | Medium Term                   | 3 to 4 years    |
| Medium to Long Duration  | Medium to Long Term           | 4 to 7 years    |
| Long Duration            | Long Term                     | over 7 years    |
| Dynamic Bond             | Dynamic Term                  | across duration |
| Floater                  | Floating Interest Rates       | 65% floating    |
| Banking and PSU          | Banking and PSU Debt          |                 |

The circular splits Sectoral/ Thematic into Sectoral and Thematic, renames ELSS to ELSS - Tax
Saver, and adds a debt Sectoral Fund (AA+ and above in one sector). Sectoral and thematic equity
keep one key here, since the rule treats them alike.

Every text is listed exactly. A text not listed has no key and the rule withholds the scheme,
never guesses. AMFI's headings from before SEBI's 2017 categories (`Income`, `Growth`, a bare
`Liquid`, `Gilt`, `Money Market`, `Balanced`, `Floating Rate`) stay unmapped: the schemes under
them predate the category rules, so which category they would be is a guess. None is a live
direct plan in those headings on 7 Dec 2026, apart from closed-ended plans under `Income`.
"""

from collections.abc import Iterable
from enum import StrEnum


def peer_category(category: str | None) -> str | None:
    if not category or not category.strip():
        return None
    group, separator, rest = category.partition(" - ")
    group = " ".join(group.split())
    if group.casefold().endswith(" schemes"):
        group = group[:-1]
    return " ".join(f"{group}{separator}{rest}".split()).casefold()


def raw_categories(categories: Iterable[str | None]) -> dict[str, list[str]]:
    """Each peer category with the category texts that map to it, most common first when
    `categories` repeats them.
    """
    counts: dict[str, dict[str, int]] = {}
    for category in categories:
        key = peer_category(category)
        if key is not None and category is not None:
            texts = counts.setdefault(key, {})
            texts[category] = texts.get(category, 0) + 1
    return {
        key: sorted(texts, key=lambda text: (-texts[text], text)) for key, texts in counts.items()
    }


class SebiCategory(StrEnum):
    LARGE_CAP = "large_cap"
    LARGE_MID_CAP = "large_mid_cap"
    MID_CAP = "mid_cap"
    SMALL_CAP = "small_cap"
    MULTI_CAP = "multi_cap"
    FLEXI_CAP = "flexi_cap"
    FOCUSED = "focused"
    VALUE = "value"
    CONTRA = "contra"
    DIVIDEND_YIELD = "dividend_yield"
    ELSS = "elss"
    SECTORAL_THEMATIC = "sectoral_thematic"
    OVERNIGHT = "overnight"
    LIQUID = "liquid"
    ULTRA_SHORT = "ultra_short"
    LOW_DURATION = "low_duration"
    MONEY_MARKET = "money_market"
    SHORT_DURATION = "short_duration"
    MEDIUM_DURATION = "medium_duration"
    MEDIUM_LONG_DURATION = "medium_long_duration"
    LONG_DURATION = "long_duration"
    DYNAMIC_BOND = "dynamic_bond"
    CORPORATE_BOND = "corporate_bond"
    CREDIT_RISK = "credit_risk"
    BANKING_PSU = "banking_psu"
    GILT = "gilt"
    GILT_10Y = "gilt_10y"
    FLOATER = "floater"
    DEBT_SECTORAL = "debt_sectoral"
    FIXED_TERM = "fixed_term"
    CONSERVATIVE_HYBRID = "conservative_hybrid"
    BALANCED_HYBRID = "balanced_hybrid"
    AGGRESSIVE_HYBRID = "aggressive_hybrid"
    BALANCED_ADVANTAGE = "balanced_advantage"
    MULTI_ASSET = "multi_asset"
    ARBITRAGE = "arbitrage"
    EQUITY_SAVINGS = "equity_savings"
    RETIREMENT = "retirement"
    CHILDRENS = "childrens"
    LIFE_CYCLE = "life_cycle"
    INDEX_FUND = "index_fund"
    ETF = "etf"
    FOF_DOMESTIC = "fof_domestic"
    FOF_OVERSEAS = "fof_overseas"


# The 2026 name first where SEBI renamed a category.
LABELS: dict[SebiCategory, str] = {
    SebiCategory.LARGE_CAP: "Large Cap",
    SebiCategory.LARGE_MID_CAP: "Large & Mid Cap",
    SebiCategory.MID_CAP: "Mid Cap",
    SebiCategory.SMALL_CAP: "Small Cap",
    SebiCategory.MULTI_CAP: "Multi Cap",
    SebiCategory.FLEXI_CAP: "Flexi Cap",
    SebiCategory.FOCUSED: "Focused",
    SebiCategory.VALUE: "Value",
    SebiCategory.CONTRA: "Contra",
    SebiCategory.DIVIDEND_YIELD: "Dividend Yield",
    SebiCategory.ELSS: "ELSS - Tax Saver",
    SebiCategory.SECTORAL_THEMATIC: "Sectoral or Thematic",
    SebiCategory.OVERNIGHT: "Overnight",
    SebiCategory.LIQUID: "Liquid",
    SebiCategory.ULTRA_SHORT: "Ultra Short Term (was Ultra Short Duration)",
    SebiCategory.LOW_DURATION: "Ultra Short to Short Term (was Low Duration)",
    SebiCategory.MONEY_MARKET: "Money Market",
    SebiCategory.SHORT_DURATION: "Short Term (was Short Duration)",
    SebiCategory.MEDIUM_DURATION: "Medium Term (was Medium Duration)",
    SebiCategory.MEDIUM_LONG_DURATION: "Medium to Long Term (was Medium to Long Duration)",
    SebiCategory.LONG_DURATION: "Long Term (was Long Duration)",
    SebiCategory.DYNAMIC_BOND: "Dynamic Term (was Dynamic Bond)",
    SebiCategory.CORPORATE_BOND: "Corporate Bond",
    SebiCategory.CREDIT_RISK: "Credit Risk",
    SebiCategory.BANKING_PSU: "Banking and PSU Debt",
    SebiCategory.GILT: "Gilt",
    SebiCategory.GILT_10Y: "10-year Constant Maturity Gilt",
    SebiCategory.FLOATER: "Floating Interest Rates (was Floater)",
    SebiCategory.DEBT_SECTORAL: "Sectoral debt",
    SebiCategory.FIXED_TERM: "Fixed Term Plan",
    SebiCategory.CONSERVATIVE_HYBRID: "Conservative Hybrid",
    SebiCategory.BALANCED_HYBRID: "Balanced Hybrid",
    SebiCategory.AGGRESSIVE_HYBRID: "Aggressive Hybrid",
    SebiCategory.BALANCED_ADVANTAGE: "Balanced Advantage or Dynamic Asset Allocation",
    SebiCategory.MULTI_ASSET: "Multi Asset Allocation",
    SebiCategory.ARBITRAGE: "Arbitrage",
    SebiCategory.EQUITY_SAVINGS: "Equity Savings",
    SebiCategory.RETIREMENT: "Retirement",
    SebiCategory.CHILDRENS: "Children's",
    SebiCategory.LIFE_CYCLE: "Life Cycle",
    SebiCategory.INDEX_FUND: "Index fund",
    SebiCategory.ETF: "ETF",
    SebiCategory.FOF_DOMESTIC: "Fund of funds, domestic",
    SebiCategory.FOF_OVERSEAS: "Fund of funds, overseas",
}

_TEXTS: dict[SebiCategory, tuple[str, ...]] = {
    SebiCategory.LARGE_CAP: (
        "Equity Scheme - Large Cap Fund",
        "Equity Schemes - Large Cap Fund",
    ),
    SebiCategory.LARGE_MID_CAP: (
        "Equity Scheme - Large & Mid Cap Fund",
        "Equity Schemes - Large & Mid Cap Fund",
    ),
    SebiCategory.MID_CAP: ("Equity Scheme - Mid Cap Fund", "Equity Schemes - Mid Cap Fund"),
    SebiCategory.SMALL_CAP: ("Equity Scheme - Small Cap Fund", "Equity Schemes - Small Cap Fund"),
    SebiCategory.MULTI_CAP: ("Equity Scheme - Multi Cap Fund", "Equity Schemes - Multi Cap Fund"),
    SebiCategory.FLEXI_CAP: ("Equity Scheme - Flexi Cap Fund", "Equity Schemes - Flexi Cap Fund"),
    SebiCategory.FOCUSED: ("Equity Scheme - Focused Fund", "Equity Schemes - Focused Fund"),
    SebiCategory.VALUE: ("Equity Scheme - Value Fund", "Equity Schemes - Value Fund"),
    SebiCategory.CONTRA: ("Equity Scheme - Contra Fund", "Equity Schemes - Contra Fund"),
    SebiCategory.DIVIDEND_YIELD: (
        "Equity Scheme - Dividend Yield Fund",
        "Equity Schemes - Dividend Yield Fund",
    ),
    SebiCategory.ELSS: ("ELSS", "Equity Scheme - ELSS", "Equity Schemes - ELSS- Tax Saver Fund"),
    SebiCategory.SECTORAL_THEMATIC: (
        "Equity Scheme - Sectoral/ Thematic",
        "Equity Schemes - Sectoral Fund",
        "Equity Schemes - Thematic Fund",
    ),
    SebiCategory.OVERNIGHT: (
        "Debt Scheme - Overnight Fund",
        "Income/Debt Oriented Schemes - Overnight Fund",
    ),
    SebiCategory.LIQUID: (
        "Debt Scheme - Liquid Fund",
        "Income/Debt Oriented Schemes - Liquid Fund",
    ),
    SebiCategory.ULTRA_SHORT: (
        "Debt Scheme - Ultra Short Duration Fund",
        "Income/Debt Oriented Schemes - Ultra Short Term Fund",
    ),
    SebiCategory.LOW_DURATION: (
        "Debt Scheme - Low Duration Fund",
        "Income/Debt Oriented Schemes - Ultra Short to Short Term Fund",
    ),
    SebiCategory.MONEY_MARKET: (
        "Debt Scheme - Money Market Fund",
        "Income/Debt Oriented Schemes - Money Market Fund",
    ),
    SebiCategory.SHORT_DURATION: (
        "Debt Scheme - Short Duration Fund",
        "Income/Debt Oriented Schemes - Short Term Fund",
    ),
    SebiCategory.MEDIUM_DURATION: (
        "Debt Scheme - Medium Duration Fund",
        "Income/Debt Oriented Schemes - Medium Term Fund",
    ),
    SebiCategory.MEDIUM_LONG_DURATION: (
        "Debt Scheme - Medium to Long Duration Fund",
        "Income/Debt Oriented Schemes - Medium to Long Term Fund",
    ),
    SebiCategory.LONG_DURATION: (
        "Debt Scheme - Long Duration Fund",
        "Income/Debt Oriented Schemes - Long Term Fund",
    ),
    SebiCategory.DYNAMIC_BOND: (
        "Debt Scheme - Dynamic Bond",
        "Income/Debt Oriented Schemes - Dynamic Term Fund",
    ),
    SebiCategory.CORPORATE_BOND: (
        "Debt Scheme - Corporate Bond Fund",
        "Income/Debt Oriented Schemes - Corporate Bond Fund",
    ),
    SebiCategory.CREDIT_RISK: (
        "Debt Scheme - Credit Risk Fund",
        "Income/Debt Oriented Schemes - Credit Risk Fund",
    ),
    SebiCategory.BANKING_PSU: (
        "Debt Scheme - Banking and PSU Fund",
        "Income/Debt Oriented Schemes - Banking and PSU Debt Fund",
    ),
    SebiCategory.GILT: ("Debt Scheme - Gilt Fund", "Income/Debt Oriented Schemes - Gilt Fund"),
    SebiCategory.GILT_10Y: ("Income/Debt Oriented Schemes - 10-year Constant Maturity Gilt Fund",),
    SebiCategory.FLOATER: (
        "Debt Scheme - Floater Fund",
        "Income/Debt Oriented Schemes - Floating Interest Rates Fund",
    ),
    SebiCategory.DEBT_SECTORAL: ("Income/Debt Oriented Schemes - Sectoral Fund",),
    SebiCategory.FIXED_TERM: ("Income/Debt Oriented Schemes - Fixed Term Plan",),
    SebiCategory.CONSERVATIVE_HYBRID: (
        "Hybrid Scheme - Conservative Hybrid Fund",
        "Hybrid Schemes - Conservative Hybrid Fund",
    ),
    SebiCategory.BALANCED_HYBRID: (
        "Hybrid Scheme - Balanced Hybrid Fund",
        "Hybrid Schemes - Balanced Hybrid Fund",
    ),
    SebiCategory.AGGRESSIVE_HYBRID: (
        "Hybrid Scheme - Aggressive Hybrid Fund",
        "Hybrid Schemes - Aggressive Hybrid Fund",
    ),
    SebiCategory.BALANCED_ADVANTAGE: (
        "Hybrid Scheme - Dynamic Asset Allocation or Balanced Advantage",
        "Hybrid Schemes - Balanced Advantage Fund/ Dynamic Asset Allocation",
    ),
    SebiCategory.MULTI_ASSET: (
        "Hybrid Scheme - Multi Asset Allocation",
        "Hybrid Schemes - Multi Asset Allocation Fund",
    ),
    SebiCategory.ARBITRAGE: ("Hybrid Scheme - Arbitrage Fund", "Hybrid Schemes - Arbitrage Fund"),
    SebiCategory.EQUITY_SAVINGS: (
        "Hybrid Scheme - Equity Savings",
        "Hybrid Schemes - Equity Savings Fund",
    ),
    SebiCategory.RETIREMENT: (
        "Solution Oriented Scheme - Retirement Fund",
        "Solution Oriented Schemes ** - Retirement Fund",
    ),
    SebiCategory.CHILDRENS: (
        "Solution Oriented Scheme - Children\u2019s Fund",
        "Children\u2019s Fund - Childrens' Fund",
    ),
    SebiCategory.LIFE_CYCLE: (
        "Life Cycle Funds - Life Cycle Fund with Maturity of 5 Years",
        "Life Cycle Funds - Life Cycle Fund with Maturity of 10 Years",
        "Life Cycle Funds - Life Cycle Fund with Maturity of 15 Years",
        "Life Cycle Funds - Life Cycle Fund with Maturity of 30 Years",
    ),
    # AMFI's older heading holds debt index funds as well; the tracked index tells them apart.
    SebiCategory.INDEX_FUND: (
        "Other Scheme - Index Funds",
        "Index Funds - Equity Funds",
        "Index Funds - Debt Funds",
        "Index Funds - Hybrid Fund",
    ),
    SebiCategory.ETF: (
        "Other Scheme - Gold ETF",
        "Other Scheme - Other ETFs",
        "Exchange Traded Funds (ETFs) - Equity ETF",
        "Exchange Traded Funds (ETFs) - Debt ETF",
        "Exchange Traded Funds (ETFs) - Gold ETF",
        "Exchange Traded Funds (ETFs) - Silver ETF",
        "Exchange Traded Funds (ETFs) - Hybrid ETF",
        "Exchange Traded Funds (ETFs) - Other ETF",
        "Exchange Traded Funds (ETFs) - ETFs investing overseas",
        "GOLD ETFs",
        "Other ETFs",
    ),
    SebiCategory.FOF_DOMESTIC: (
        "Other Scheme - FoF Domestic",
        "Fund of Funds Scheme (Domestic) - Fund of Funds Scheme (Domestic)",
    ),
    SebiCategory.FOF_OVERSEAS: (
        "Other Scheme - FoF Overseas",
        "Overseas Fund of Funds - Fund of Funds investing overseas",
        "Fund of Funds - Overseas",
    ),
}


def _text_key(category: str) -> str:
    return " ".join(category.replace("\u2019", "'").split()).casefold()


_BY_TEXT: dict[str, SebiCategory] = {
    _text_key(text): key for key, texts in _TEXTS.items() for text in texts
}


def sebi_category(category: str | None) -> SebiCategory | None:
    """The SEBI category a stored category text names, under its 2017 or its 2026 name. None
    for a text the map does not list, which the fund rule withholds.
    """
    if not category or not category.strip():
        return None
    return _BY_TEXT.get(_text_key(category))
