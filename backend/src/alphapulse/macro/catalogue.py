"""Which macro series AlphaPulse keeps. Adding a series here is all a new one needs."""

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
