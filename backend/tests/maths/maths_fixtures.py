import csv
import json
import random
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

from alphapulse.maths import Bar

FIXTURES = Path(__file__).parent / "fixtures"
TOLERANCE = Decimal("1e-9")
ROUNDS = 60


@cache
def _ohlcv() -> tuple[dict[str, str], ...]:
    with (FIXTURES / "ohlcv.csv").open(newline="") as f:
        return tuple(csv.DictReader(f))


def closes() -> list[Decimal]:
    return [Decimal(row["close"]) for row in _ohlcv()]


def highs() -> list[Decimal]:
    return [Decimal(row["high"]) for row in _ohlcv()]


def lows() -> list[Decimal]:
    return [Decimal(row["low"]) for row in _ohlcv()]


def volumes() -> list[Decimal]:
    return [Decimal(row["volume"]) for row in _ohlcv()]


def bars() -> list[Bar]:
    return [Bar(Decimal(r["high"]), Decimal(r["low"]), Decimal(r["close"])) for r in _ohlcv()]


@cache
def _reference() -> tuple[dict[str, str], ...]:
    with (FIXTURES / "reference_indicators.csv").open(newline="") as f:
        return tuple(csv.DictReader(f))


def reference(column: str) -> list[Decimal | None]:
    return [Decimal(row[column]) if row[column] else None for row in _reference()]


def reference_cross(column: str) -> list[str | None]:
    return [
        ("up" if row[column] == "1.0" else "down") if row[column] else None for row in _reference()
    ]


def xirr_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads((FIXTURES / "reference_xirr.json").read_text())
    return cases


def hand_checks() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads((FIXTURES / "hand_checks.json").read_text())
    return cases


def max_abs_diff(actual: list[Decimal | None], expected: list[Decimal | None]) -> Decimal:
    """Largest absolute difference. A None must line up with a None, or the series disagree."""
    assert len(actual) == len(expected)
    worst = Decimal(0)
    for i, (a, e) in enumerate(zip(actual, expected, strict=True)):
        assert (a is None) == (e is None), f"warm-up differs at bar {i}: {a} vs {e}"
        if a is not None and e is not None:
            worst = max(worst, abs(a - e))
    return worst


def seeded(seed: int) -> random.Random:
    return random.Random(seed)  # noqa: S311  # reproducible test data, not security
