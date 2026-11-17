"""The research funnel's sectors and how an instrument is placed in one.

Every NSE industry maps to one sector, except Financial Services, which is too broad to score
as one: banks, NBFCs, insurers and capital-market firms run on different numbers. Its members
are placed by name rules, and each placement is a proposal Kushagra confirms or changes.
"""

import re
from dataclasses import dataclass

from alphapulse.models.enums import SectorBasis

FINANCIAL_SERVICES = "Financial Services"


@dataclass(frozen=True)
class SectorDef:
    code: str
    name: str
    nse_industry: str


SECTORS = (
    SectorDef("banks", "Banks", FINANCIAL_SERVICES),
    SectorDef("nbfc", "NBFCs", FINANCIAL_SERVICES),
    SectorDef("insurance", "Insurance", FINANCIAL_SERVICES),
    SectorDef("capital_markets", "Capital markets", FINANCIAL_SERVICES),
    SectorDef("it", "Information technology", "Information Technology"),
    SectorDef("healthcare", "Healthcare", "Healthcare"),
    SectorDef("capital_goods", "Capital goods", "Capital Goods"),
    SectorDef("autos", "Autos and auto components", "Automobile and Auto Components"),
    SectorDef("fmcg", "FMCG", "Fast Moving Consumer Goods"),
    SectorDef("consumer_durables", "Consumer durables", "Consumer Durables"),
    SectorDef("consumer_services", "Consumer services", "Consumer Services"),
    SectorDef("construction_materials", "Construction materials", "Construction Materials"),
    SectorDef("construction", "Construction", "Construction"),
    SectorDef("realty", "Realty", "Realty"),
    SectorDef("metals_mining", "Metals and mining", "Metals & Mining"),
    SectorDef("oil_gas", "Oil, gas and fuels", "Oil Gas & Consumable Fuels"),
    SectorDef("power", "Power", "Power"),
    SectorDef("chemicals", "Chemicals", "Chemicals"),
    SectorDef("telecom", "Telecom", "Telecommunication"),
    SectorDef("services", "Services", "Services"),
    SectorDef("media", "Media and entertainment", "Media Entertainment & Publication"),
    SectorDef("textiles", "Textiles", "Textiles"),
    SectorDef("forest_materials", "Forest materials", "Forest Materials"),
    SectorDef("diversified", "Diversified", "Diversified"),
)

_BY_INDUSTRY = {s.nse_industry: s for s in SECTORS if s.nse_industry != FINANCIAL_SERVICES}

# Checked in order; the first match wins. Banks come first so "Small Finance Bank" is a bank.
_FINANCIAL_RULES = (
    ("banks", re.compile(r"\bBank\b")),
    ("insurance", re.compile(r"Insurance|Assurance")),
    (
        "capital_markets",
        re.compile(
            r"Asset Management|\bAMC\b|Exchange|Depository|Computer Age Management|Kfin"
            r"|Wealth|\bWAM\b",
            re.IGNORECASE,
        ),
    ),
)


class UnknownIndustryError(ValueError):
    """A file names an NSE industry the sector list does not cover."""


@dataclass(frozen=True)
class Placement:
    sector_code: str
    basis: SectorBasis
    reason: str


def place(company_name: str, nse_industry: str) -> Placement:
    if nse_industry != FINANCIAL_SERVICES:
        sector = _BY_INDUSTRY.get(nse_industry)
        if sector is None:
            raise UnknownIndustryError(nse_industry)
        return Placement(sector.code, SectorBasis.INDUSTRY, f"NSE industry {nse_industry}")
    for code, rule in _FINANCIAL_RULES:
        if match := rule.search(company_name):
            return Placement(
                code,
                SectorBasis.NAME_RULE,
                f"Financial Services; the name contains {match.group(0)!r}",
            )
    return Placement(
        "nbfc",
        SectorBasis.NAME_RULE,
        "Financial Services; no name rule matched, so NBFCs until checked",
    )
