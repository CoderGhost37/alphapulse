from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from maths_fixtures import hand_checks

from alphapulse.maths import Bar, Reading, atr, ema, macd, rsi, sma

EXACT_TO = Fraction(1, 10**24)


def run(case: dict[str, Any]) -> Any:
    params = case["params"]
    if case["indicator"] == "atr":
        return atr([Bar(*(Decimal(v) for v in b)) for b in case["bars"]], **params)
    closes = [Decimal(v) for v in case["closes"]]
    functions: dict[str, Callable[..., Any]] = {"sma": sma, "ema": ema, "rsi": rsi, "macd": macd}
    return functions[case["indicator"]](closes, **params)


def assert_matches(readings: list[Reading], expected: list[str | None]) -> None:
    assert len(readings) == len(expected)
    for i, (reading, want) in enumerate(zip(readings, expected, strict=True)):
        if want is None:
            assert reading.value is None, f"bar {i} should still be warming up"
        else:
            assert reading.value is not None, f"bar {i} should have a value"
            assert abs(Fraction(reading.value) - Fraction(want)) < EXACT_TO, f"bar {i}"


@pytest.mark.parametrize("case", hand_checks(), ids=lambda c: c["name"])
def test_values_match_exact_rational_arithmetic(case: dict[str, Any]) -> None:
    result = run(case)
    if case["indicator"] == "macd":
        assert_matches([r.line for r in result], case["expected"]["line"])
        assert_matches([r.signal for r in result], case["expected"]["signal"])
        assert_matches([r.histogram for r in result], case["expected"]["histogram"])
    else:
        assert_matches(result, case["expected"])
