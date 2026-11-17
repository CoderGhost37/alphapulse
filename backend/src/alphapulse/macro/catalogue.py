"""Which macro series AlphaPulse keeps. Adding a series here is all a new one needs."""

from dataclasses import dataclass

from alphapulse.models.enums import MacroFrequency, Source

# India, the US, China and the world: India's own path and its two biggest outside drivers.
COUNTRIES = ("IND", "USA", "CHN")
WORLD_BANK_WORLD = "WLD"
IMF_WORLD = "WEOWORLD"

# The IIP base year AlphaPulse reads. MOSPI has no rows on it before 2023 (17 Nov 2026).
IIP_BASE_YEAR = "2022-23"
IIP_FIRST_YEAR = 2023


@dataclass(frozen=True)
class SeriesSpec:
    source: Source
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    geography: str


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
