"""Which macro series AlphaPulse keeps. Adding a series here is all a new one needs."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Literal, assert_never

from alphapulse.models.enums import MacroFrequency, Source

# India, the US, China and the world: India's own path and its two biggest outside drivers.
COUNTRIES = ("IND", "USA", "CHN")
WORLD_BANK_WORLD = "WLD"
IMF_WORLD = "WEOWORLD"

# The IIP base year AlphaPulse reads. MOSPI has no rows on it before 2023 (17 Nov 2026).
IIP_BASE_YEAR = "2022-23"
IIP_FIRST_YEAR = 2023

# The CPI base year AlphaPulse reads, and only MOSPI's Current series on it. Its Back series is
# the 2012-base index rescaled (Dec 2024: 195.4 there, 102.90 here, 5.22% inflation in both), so
# joining it to Current would splice two baskets at Jan 2025 (checked 18 Nov 2026).
CPI_BASE_YEAR = "2024"
# The All India, Combined, CPI (General) codes from MOSPI's 2024 filter list.
CPI_QUERY = {
    "base_year": CPI_BASE_YEAR,
    "series": "Current",
    "state_code": "1",
    "sector_code": "3",
    "division_code": "0",
}
# What every row of that query says. Anything else came through a filter MOSPI ignored.
CPI_ROW: dict[str, str | None] = {
    "base_year": CPI_BASE_YEAR,
    "series": "Current",
    "state": "All India",
    "sector": "Combined",
    "division": "CPI (General)",
    "group": None,
    "class": None,
    "sub_class": None,
    "item": None,
}

# The Office of the Economic Adviser compiles WPI and MOSPI's eSankhyiki API serves it. Each base
# year is its own basket, so AlphaPulse reads only the 2022-23 base, which has rows from 2023,
# and never splices the older bases on (contract checked 18 Nov 2026).
WPI_BASE_YEAR = "2022-23"
# Major group 1000000000 on the 2022-23 base is the all-commodities headline.
WPI_QUERY = {"base_year": WPI_BASE_YEAR, "major_group_code": "1000000000"}
# What every row of that query says. Anything else came through a filter MOSPI ignored.
WPI_ROW: dict[str, str | None] = {
    "base_year": WPI_BASE_YEAR,
    "major_group": "Wholesale Price Index",
    "group": None,
    "sub_group": None,
    "sub_sub_group": None,
    "item": None,
}


# MOSPI's national accounts on the 2022-23 base. Its constant prices are 2022-23 prices, and the
# 2011-12 base is another price level, so AlphaPulse never splices it on (checked 18 Nov 2026).
GVA_BASE_YEAR = "2022-23"
# Indicator 1 is national GVA. There is no `year` filter: a release can revise every quarter of
# the base, so every run reads all of them, one industry at a time.
GVA_QUERY = {
    "indicator_code": "1",
    "base_year": GVA_BASE_YEAR,
    "series": "Current",
    "frequency_code": "Quarterly",
}
# Each quarterly industry code with the name its rows carry, from MOSPI's filter list for the
# query above: the eight broad sectors and the total. Rows carry the name and not the code, so
# checking the name is what ties a row to the code it was asked for.
GVA_INDUSTRIES: Mapping[int, str] = {
    1: "Agriculture, Livestock, Forestry and Fishing",
    2: "Mining and Quarrying",
    3: "Manufacturing",
    4: "Electricity, Gas, Water Supply & Other Utility Services",
    5: "Construction",
    6: "Trade, Hotels, Transport, Communication & Services Related to Broadcasting",
    9: "Financial, Real Estate & Professional Services",
    12: "Public Administration, Defence & Other Services",
    15: "Total Gross Value Added",
}
# What every row of the query says besides its industry. Anything else came through a filter
# MOSPI ignored. A revision label would mean several estimates of one quarter, which nothing in a
# row puts in order.
GVA_ROW: dict[str, str | None] = {
    "base_year": GVA_BASE_YEAR,
    "series": "Current",
    "indicator": "Gross Value Added",
    "frequency": "Quarterly",
    "revision": None,
    "subindustry": None,
    "institutional_sector": None,
    "unit": "₹ Crore",
}


@dataclass(frozen=True)
class SeriesSpec:
    source: Source
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    geography: str
    # The month the series' years start in, as `MacroSeries.year_start_month` describes.
    year_start_month: int = 1

    def __post_init__(self) -> None:
        if not 1 <= self.year_start_month <= 12:
            raise ValueError(f"{self.code} starts its year in month {self.year_start_month}")

    def starts_period(self, day: date) -> bool:
        """Whether `day` is the first day of one of this series' periods."""
        match self.frequency:
            case MacroFrequency.MONTHLY:
                months = 1
            case MacroFrequency.QUARTERLY:
                months = 3
            case MacroFrequency.ANNUAL:
                months = 12
            case unknown:
                assert_never(unknown)
        return day.day == 1 and (day.month - self.year_start_month) % months == 0


@dataclass(frozen=True)
class Indicator:
    code: str
    name: str
    unit: str


WORLD_BANK_INDICATORS = (
    Indicator("NY.GDP.MKTP.KD.ZG", "Real GDP growth", "% a year"),
    Indicator("FP.CPI.TOTL.ZG", "CPI inflation", "% a year"),
    Indicator("NE.EXP.GNFS.KD.ZG", "Export volume growth", "% a year"),
)

IMF_INDICATORS = (
    Indicator("NGDP_RPCH", "Real GDP growth, WEO with projections", "% a year"),
    Indicator("PCPIPCH", "CPI inflation, WEO with projections", "% a year"),
    Indicator("BCA_NGDPD", "Current account balance, WEO with projections", "% of GDP"),
)


# Series ID, geography, then name and unit. Each is FRED's monthly average of a daily series.
FRED_SERIES = (
    ("DGS10", "USA", Indicator("DGS10", "US 10-year Treasury yield", "%, monthly average")),
    ("DFF", "USA", Indicator("DFF", "US federal funds rate", "%, monthly average")),
    (
        "DTWEXBGS",
        "USA",
        Indicator("DTWEXBGS", "US dollar index, broad", "index, Jan 2006 = 100, monthly average"),
    ),
    (
        "DCOILBRENTEU",
        "WLD",
        Indicator("DCOILBRENTEU", "Brent crude oil", "US$ a barrel, monthly average"),
    ),
    ("DEXINUS", "IND", Indicator("DEXINUS", "Rupees per US dollar", "₹ per US$, monthly average")),
)


def fred_series() -> list[tuple[str, SeriesSpec]]:
    return [
        (
            series_id,
            SeriesSpec(
                source=Source.FRED,
                code=series_id,
                name=indicator.name,
                unit=indicator.unit,
                frequency=MacroFrequency.MONTHLY,
                geography=geography,
            ),
        )
        for series_id, geography, indicator in FRED_SERIES
    ]


def world_bank_series() -> list[tuple[Indicator, SeriesSpec]]:
    return [
        (
            indicator,
            SeriesSpec(
                source=Source.WORLD_BANK,
                code=f"{indicator.code}:{country}",
                name=indicator.name,
                unit=indicator.unit,
                frequency=MacroFrequency.ANNUAL,
                geography=country,
            ),
        )
        for indicator in WORLD_BANK_INDICATORS
        for country in (*COUNTRIES, WORLD_BANK_WORLD)
    ]


def imf_series(indicator: Indicator) -> list[tuple[str, SeriesSpec]]:
    """Each country code as DataMapper keys it, with the series stored for it."""
    return [
        (
            country,
            SeriesSpec(
                source=Source.IMF,
                code=f"{indicator.code}:{country}",
                name=indicator.name,
                unit=indicator.unit,
                frequency=MacroFrequency.ANNUAL,
                geography=WORLD_BANK_WORLD if country == IMF_WORLD else country,
            ),
        )
        for country in (*COUNTRIES, IMF_WORLD)
    ]


def iip_series(
    base_year: str, kind: str, category: str, sub_category: str, measure: str
) -> SeriesSpec:
    """An IIP series for one category and measure (`index` or `growth`)."""
    parts = ("general index",) if kind == "General" else (category, sub_category)
    label = ", ".join(("IIP", *(part for part in parts if part)))
    return SeriesSpec(
        source=Source.MOSPI,
        code=":".join(("iip", base_year, kind, category, sub_category, measure)),
        name=label if measure == "index" else f"{label}, growth",
        unit=f"index, {base_year} = 100" if measure == "index" else "% on a year earlier",
        frequency=MacroFrequency.MONTHLY,
        geography="IND",
    )


def cpi_series(base_year: str, measure: Literal["index", "inflation"]) -> SeriesSpec:
    """All India CPI (General), rural and urban combined, on one base year."""
    index = measure == "index"
    return SeriesSpec(
        source=Source.MOSPI,
        code=":".join(("cpi", base_year, "All India", "Combined", "General", measure)),
        name=f"CPI{'' if index else ' inflation'}, All India combined, {base_year} base",
        unit=f"index, {base_year} = 100" if index else "% on a year earlier",
        frequency=MacroFrequency.MONTHLY,
        geography="IND",
    )


WPI_SERIES = SeriesSpec(
    source=Source.MOSPI,
    code=f"wpi:{WPI_BASE_YEAR}:All commodities:index",
    name=f"WPI, all commodities, {WPI_BASE_YEAR} base",
    unit=f"index, {WPI_BASE_YEAR} = 100",
    frequency=MacroFrequency.MONTHLY,
    geography="IND",
)


def gva_series(industry_code: int) -> SeriesSpec:
    """Real GVA for one industry, by quarter of India's financial year, which starts in April."""
    return SeriesSpec(
        source=Source.MOSPI,
        code=f"nas:{GVA_BASE_YEAR}:gva:quarterly:{industry_code}:constant",
        name=f"Real GVA, {GVA_INDUSTRIES[industry_code]}",
        unit=f"₹ crore at {GVA_BASE_YEAR} prices",
        frequency=MacroFrequency.QUARTERLY,
        geography="IND",
        year_start_month=4,
    )
