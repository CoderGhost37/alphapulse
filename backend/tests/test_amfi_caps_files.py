"""AMFI's two official files, read whole. They are not in the repo, so these tests run only when
ALPHAPULSE_AMFI_FILES names a folder holding them under AMFI's own file names.

Each average is checked against the cell's text read straight from the sheet XML, not through
the reader under test.
"""

import hashlib
import os
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest

from alphapulse.models.enums import CapCategory
from alphapulse.universe.amfi_caps import CapFile, read_cap_file
from alphapulse.universe.importer import parse_constituents

FOLDER = os.environ.get("ALPHAPULSE_AMFI_FILES")
pytestmark = pytest.mark.skipif(
    not FOLDER, reason="set ALPHAPULSE_AMFI_FILES to the folder holding AMFI's two files"
)
NIFTY_500 = Path(__file__).parent / "fixtures" / "universe" / "ind_nifty500list.csv"
LARGE, MID, SMALL = CapCategory.LARGE, CapCategory.MID, CapCategory.SMALL


@dataclass(frozen=True)
class Official:
    name: str
    sha256: str
    period_end: date
    counts: dict[CapCategory, int]
    reits: int
    members: dict[CapCategory, int]
    # Nifty 500 ISINs the list does not have, besides the file's placeholder row.
    not_listed: frozenset[str]


OFFICIAL = [
    Official(
        "AverageMarketCapitalization30Jun2026.xlsx",
        "8e1256541331be9929abfeb1cd8531d72bd5e610559ef3b4ff77916c790a97ed",
        date(2026, 6, 30),
        {LARGE: 100, MID: 150, SMALL: 5177},
        6,
        {LARGE: 100, MID: 147, SMALL: 252},
        # TD Power: AMFI lists INE419M01027.
        frozenset({"INE419M01035"}),
    ),
    Official(
        "AverageMarketCapitalization31Dec2025.xlsx",
        "2257c50a74fe0e6610d121c9e02187358383ceb5fec0aee241c2426ce166c0af",
        date(2025, 12, 31),
        {LARGE: 100, MID: 150, SMALL: 5122},
        0,
        {LARGE: 99, MID: 147, SMALL: 239},
        frozenset(
            {
                "INE732I01021",
                "INE2OVN25015",
                "INE05XR01022",
                "INE0FDU25010",
                "INE05HV01027",
                "INE647U01026",
                "INE041025011",
                "INE212S01015",
                "INE237A01036",
                "INE745G01043",
                "INE419M01035",
                "INE1CDF01017",
                "INE1CLE01013",
                "INE704J01044",
                "INE694L01019",
            }
        ),
    ),
]


def averages_in_xml(content: bytes) -> dict[int, str]:
    """Column J's stored text by row, from the sheet XML."""
    sheet = zipfile.ZipFile(BytesIO(content)).read("xl/worksheets/sheet1.xml")
    formula = rb"(?:<f[^>]*/>|<f[^>]*>[^<]*</f>)?"
    cells = re.findall(rb'<c r="J([0-9]+)"[^>]*>' + formula + rb"<v>([^<]*)</v>", sheet)
    return {int(row): text.decode() for row, text in cells if int(row) > 2}


@pytest.fixture(scope="module", params=OFFICIAL, ids=lambda official: official.name)
def official(request: pytest.FixtureRequest) -> tuple[Official, bytes, CapFile]:
    expected: Official = request.param
    assert FOLDER
    content = (Path(FOLDER) / expected.name).read_bytes()
    return expected, content, read_cap_file(content)


def test_the_file_is_amfis(official: tuple[Official, bytes, CapFile]) -> None:
    expected, content, _ = official

    assert hashlib.sha256(content).hexdigest() == expected.sha256


def test_every_row_is_read_with_its_category(official: tuple[Official, bytes, CapFile]) -> None:
    expected, _, found = official

    assert found.period_end == expected.period_end
    assert len(found.entries) == sum(expected.counts.values())
    assert [entry.rank for entry in found.entries] == list(range(1, len(found.entries) + 1))
    assert Counter(entry.category for entry in found.entries) == expected.counts
    assert sum(entry.isin[7:9] == "25" for entry in found.entries) == expected.reits


def test_every_average_is_the_cells_exact_text(official: tuple[Official, bytes, CapFile]) -> None:
    _, content, found = official
    texts = averages_in_xml(content)

    assert len(texts) == len(found.entries)
    for entry in found.entries:
        stored = Decimal(texts[entry.rank + 2])
        assert entry.average_crore.as_tuple() == stored.as_tuple(), entry.rank


def test_nifty_500_members_join_on_exact_isin(official: tuple[Official, bytes, CapFile]) -> None:
    expected, _, found = official
    members = {row.isin for row in parse_constituents(NIFTY_500.read_bytes()).rows}
    listed = {entry.isin: entry.category for entry in found.entries}

    assert len(members) == 500
    assert Counter(listed[isin] for isin in members if isin in listed) == expected.members
    assert members - listed.keys() == expected.not_listed
