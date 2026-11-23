"""Month files as the mutual fund consensus build writes them, for tests of the fund picks."""

import json
from pathlib import Path
from typing import Any


def isin(i: int) -> str:
    return f"INE{i:04d}A0101"


def row(
    i: int,
    total: str,
    *,
    previous: str | None = "100",
    schemes: int = 10,
    foreign: bool = False,
    changes: tuple[int, int, int, int] = (1, 2, 1, 0),
) -> dict[str, Any]:
    added, increased, reduced, removed = changes
    return {
        "isin": f"US{i:09d}0" if foreign else isin(i),
        "name": f"Stock {i} Limited",
        "industry": "Banks",
        "foreign": foreign,
        "total_weight_pct": total,
        "schemes": schemes,
        "amcs": min(schemes, 5),
        "value_crore": "1234.56",
        "share_pct": "0.5000",
        "added": added,
        "increased": increased,
        "reduced": reduced,
        "removed": removed,
        "previous_total_weight_pct": previous,
        "previous_schemes": None if previous is None else (10 if previous != "0.0000" else 0),
    }


def month(
    month: str,
    rows: list[dict[str, Any]],
    *,
    previous: str | None = None,
    read: int = 330,
    expected: int = 333,
) -> dict[str, Any]:
    if previous is None:
        rows = [{**r, "previous_total_weight_pct": None, "previous_schemes": None} for r in rows]
    return {
        "format": 1,
        "month": month,
        "previous_month": previous,
        "schemes_read": read,
        "schemes_expected": expected,
        "schemes_compared": 0 if previous is None else read - 3,
        "stocks": rows,
    }


def standard_rows(count: int = 40) -> list[dict[str, Any]]:
    """Stock 1 is the most held, stock `count` the least, all Indian."""
    return [row(i, f"{1000 - i * 10}.0000") for i in range(1, count + 1)]


def write(store: Path, document: dict[str, Any], name: str | None = None) -> Path:
    path = store / "out" / (name or f"fund-consensus-{document['month']}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path
