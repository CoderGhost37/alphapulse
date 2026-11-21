"""Build the scheme master from AMFI's NAVAll.txt: one row per scheme, with its workbook tab when it is an equity scheme."""

import csv
import dataclasses
import pathlib
import re

CATEGORY_TABS = {
    "large cap fund": "Large Cap",
    "large & mid cap fund": "Large & Mid Cap",
    "mid cap fund": "Mid Cap",
    "small cap fund": "Small Cap",
    "multi cap fund": "Multi Cap",
    "flexi cap fund": "Flexi Cap",
    "focused fund": "Focused",
    "value fund": "Value",
    "contra fund": "Contra",
    "dividend yield fund": "Dividend Yield",
    "elss": "ELSS",
    "elss- tax saver fund": "ELSS",
    "sectoral/ thematic": "Sectoral & Thematic",
    "sectoral fund": "Sectoral & Thematic",
    "thematic fund": "Sectoral & Thematic",
}
TAB_ORDER = [
    "Large Cap",
    "Large & Mid Cap",
    "Flexi Cap",
    "Multi Cap",
    "Mid Cap",
    "Small Cap",
    "Focused",
    "Value",
    "Contra",
    "Dividend Yield",
    "ELSS",
    "Sectoral & Thematic",
]
# Sector and theme mandates force the holdings, so they say little about what managers choose freely.
RANKED_TABS = [tab for tab in TAB_ORDER if tab != "Sectoral & Thematic"]
HEADER = re.compile(r"^(Open Ended|Close Ended|Interval Fund) Schemes\s*\((.*)\)\s*$")


@dataclasses.dataclass(frozen=True)
class Scheme:
    amc: str
    name: str
    amfi_category: str
    tab: str


def amc_slug(amc: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", amc.lower().replace(" mutual fund", "")).strip("-")


def read_master(nav_all: pathlib.Path) -> list[Scheme]:
    schemes: dict[tuple[str, str], Scheme] = {}
    category = amc = ""
    for raw in nav_all.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("Scheme Code;"):
            continue
        header = HEADER.match(line)
        if header:
            category = header.group(2)
            continue
        parts = line.split(";")
        if len(parts) < 6:
            amc = line
            continue
        group, _, sub = category.partition(" - ")
        tab = ""
        if group.lower().startswith("equity scheme"):
            tab = CATEGORY_TABS[sub.strip().lower()]
        name = parts[3].strip()
        schemes.setdefault((amc, name), Scheme(amc, name, category, tab))
    return list(schemes.values())


def write_master(schemes: list[Scheme], path: pathlib.Path) -> None:
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["amc", "amc_slug", "tab", "scheme", "amfi_category"])
        for s in sorted(schemes, key=lambda s: (s.amc, s.tab, s.name)):
            writer.writerow([s.amc, amc_slug(s.amc), s.tab, s.name, s.amfi_category])
