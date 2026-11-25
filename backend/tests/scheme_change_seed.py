"""Change files as the mutual fund consensus build writes them, for tests of fund conviction."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.picks.scheme_changes import ingest_file


def isin(i: int) -> str:
    return f"INE{i:04d}A0101"


def change(
    i: int, before: str | None, after: str | None, status: str | None = None
) -> dict[str, Any]:
    """Stock `i` in one scheme. The status follows the weights unless given."""
    if status is None:
        status = "added" if before is None else "removed" if after is None else "increased"
    both = before is not None and after is not None
    return {
        "isin": isin(i),
        "status": status,
        "previous_weight_pct": before,
        "weight_pct": after,
        "shares_change_pct": "10.0000" if both else None,
    }


def scheme(
    name: str,
    changes: list[dict[str, Any]],
    *,
    amc: str | None = None,
    category: str = "Flexi Cap",
) -> dict[str, Any]:
    return {
        "category": category,
        "amc": amc or f"{name} Mutual Fund",
        "scheme": name,
        "diversified": category != "Sectoral & Thematic",
        "changes": changes,
    }


def change_file(
    month: str,
    schemes: list[dict[str, Any]],
    *,
    previous: str = "2026-09",
    not_compared: tuple[str, ...] = (),
) -> dict[str, Any]:
    isins = sorted({c["isin"] for s in schemes for c in s["changes"]})
    return {
        "format": 1,
        "month": month,
        "previous_month": previous,
        "schemes_expected": 589,
        "amcs_not_compared": list(not_compared),
        "stocks": [
            {
                "isin": i,
                "name": f"Stock {int(i[3:7])} Limited",
                "industry": "Banks",
                "foreign": False,
            }
            for i in isins
        ],
        "schemes": schemes,
    }


def write_changes(store: Path, document: dict[str, Any], name: str | None = None) -> Path:
    path = store / "out" / (name or f"fund-scheme-changes-{document['month']}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document))
    return path


def ingest_changes(engine: Engine, store: Path, document: dict[str, Any], at: datetime) -> None:
    path = write_changes(store, document)
    with Session(engine) as session:
        ingest_file(session, path, at, None)
        session.commit()
