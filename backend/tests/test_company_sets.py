from pathlib import Path

import pytest

from alphapulse.companies import sets
from alphapulse.companies.sets import InvalidMetricSetError, MetricTier, load_sets
from alphapulse.universe.sectors import SECTORS

FINANCIAL = "metrics:\n  - {id: roe, weight: 1, min_years: 2, source: test}\n"
DEFAULT = "metrics:\n  - {id: operating_margin, weight: 1, min_years: 1, source: test}\n"
VALID = {
    "default.yaml": DEFAULT,
    **{f"{code}.yaml": FINANCIAL for code in ("banks", "nbfc", "insurance", "capital_markets")},
}


def write(directory: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8")
    return directory


def test_every_sector_resolves_to_a_shipped_set() -> None:
    shipped = sets.shipped()

    assert set(shipped) == {sector.code for sector in SECTORS}
    assert {code: shipped[code].file for code in ("banks", "it", "power", "insurance")} == {
        "banks": "banks.yaml",
        "it": "it.yaml",
        "power": "default.yaml",
        "insurance": "insurance.yaml",
    }


def test_eps_growth_and_share_dilution_count_in_every_set_that_lists_them() -> None:
    weights = {
        (found.file, entry.id): entry.weight
        for found in sets.shipped().values()
        for entry in found.entries
        if entry.id in ("eps_cagr_3y", "share_dilution_3y")
    }

    assert ("default.yaml", "share_dilution_3y") in weights
    assert ("banks.yaml", "eps_cagr_3y") in weights
    assert {key: weight for key, weight in weights.items() if weight <= 0} == {}


def test_a_tier_b_kpi_has_no_calculator() -> None:
    nim = next(entry for entry in sets.shipped()["banks"].entries if entry.id == "nim")

    assert (nim.tier, nim.label, nim.metric) == (MetricTier.B, "Net interest margin", None)


def test_a_valid_directory_loads(tmp_path: Path) -> None:
    loaded = load_sets(write(tmp_path, VALID))

    assert loaded["it"].file == "default.yaml"
    assert [entry.id for entry in loaded["banks"].entries] == ["roe"]


def entry(text: str) -> str:
    return f"metrics:\n  - {text}\n"


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"it.yaml": entry("{id: ebitda, weight: 1, min_years: 1, source: s}")}, "unknown"),
        (
            {"banks.yaml": entry("{id: operating_margin, weight: 1, min_years: 1, source: s}")},
            "does not apply to banks",
        ),
        (
            {"it.yaml": entry("{id: book_value_cagr_3y, weight: 1, min_years: 4, source: s}")},
            "does not apply to it",
        ),
        ({"it.yaml": entry("{id: roe, weight: 11, min_years: 2, source: s}")}, "less than"),
        ({"it.yaml": entry("{id: roe, weight: -1, min_years: 2, source: s}")}, "greater than"),
        ({"cement.yaml": FINANCIAL}, "no sector has the code cement"),
        ({"it.yaml": entry("{id: roe, weight: 1, min_years: 1, source: s}")}, "reads 2 years"),
        (
            {"it.yaml": entry("{id: roe, tier: B, label: R, weight: 1, min_years: 2, source: s}")},
            "is a Tier A metric",
        ),
        ({"it.yaml": entry("{id: nim, tier: B, weight: 1, min_years: 1, source: s}")}, "label"),
        (
            {"it.yaml": FINANCIAL + "  - {id: roe, weight: 2, min_years: 2, source: s}\n"},
            "listed twice",
        ),
    ],
)
def test_a_set_breaking_a_rule_is_refused(
    tmp_path: Path, files: dict[str, str], expected: str
) -> None:
    with pytest.raises(InvalidMetricSetError, match=expected):
        load_sets(write(tmp_path, {**VALID, **files}))


def test_a_financial_sector_without_its_own_file_is_checked_against_the_default(
    tmp_path: Path,
) -> None:
    files = {name: text for name, text in VALID.items() if name != "insurance.yaml"}

    with pytest.raises(InvalidMetricSetError, match="does not apply to insurance"):
        load_sets(write(tmp_path, files))


def test_every_sector_needs_a_set(tmp_path: Path) -> None:
    files = {name: text for name, text in VALID.items() if name != "default.yaml"}

    with pytest.raises(InvalidMetricSetError, match="no set for"):
        load_sets(write(tmp_path, files))
