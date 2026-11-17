"""Regenerate hand_checks.json: small worked examples in exact rational arithmetic.

Standard library only. Each case is short enough to verify on paper. Expected values are exact
fractions written as "numerator/denominator", so the tests can compare without a float in sight.
"""

import json
from fractions import Fraction
from pathlib import Path
from typing import Any

F = Fraction


def text(value: Fraction | None) -> str | None:
    return None if value is None else f"{value.numerator}/{value.denominator}"


def sma(xs: list[Fraction], n: int) -> list[Fraction | None]:
    return [None if i + 1 < n else sum(xs[i + 1 - n : i + 1], F(0)) / n for i in range(len(xs))]


def ema(xs: list[Fraction], n: int) -> list[Fraction | None]:
    out: list[Fraction | None] = [None] * len(xs)
    k = F(2, n + 1)
    out[n - 1] = sum(xs[:n], F(0)) / n
    for i in range(n, len(xs)):
        previous = out[i - 1]
        assert previous is not None
        out[i] = previous + k * (xs[i] - previous)
    return out


def rsi(xs: list[Fraction], n: int) -> list[Fraction | None]:
    gains = [max(xs[i] - xs[i - 1], F(0)) for i in range(1, len(xs))]
    losses = [max(xs[i - 1] - xs[i], F(0)) for i in range(1, len(xs))]
    avg_gain = sum(gains[:n], F(0)) / n
    avg_loss = sum(losses[:n], F(0)) / n
    out: list[Fraction | None] = [None] * len(xs)
    out[n] = None if avg_gain + avg_loss == 0 else 100 * avg_gain / (avg_gain + avg_loss)
    for i in range(n + 1, len(xs)):
        avg_gain = (avg_gain * (n - 1) + gains[i - 1]) / n
        avg_loss = (avg_loss * (n - 1) + losses[i - 1]) / n
        out[i] = None if avg_gain + avg_loss == 0 else 100 * avg_gain / (avg_gain + avg_loss)
    return out


def atr(bars: list[tuple[Fraction, Fraction, Fraction]], n: int) -> list[Fraction | None]:
    trs = [
        max(h - low, abs(h - bars[i - 1][2]), abs(low - bars[i - 1][2]))
        for i, (h, low, _) in enumerate(bars)
        if i > 0
    ]
    out: list[Fraction | None] = [None] * len(bars)
    out[n] = sum(trs[:n], F(0)) / n
    for i in range(n + 1, len(bars)):
        previous = out[i - 1]
        assert previous is not None
        out[i] = (previous * (n - 1) + trs[i - 1]) / n
    return out


def macd(xs: list[Fraction], fast: int, slow: int, signal: int) -> dict[str, list[str | None]]:
    fast_ema, slow_ema = ema(xs, fast), ema(xs, slow)
    line = [
        None if a is None or b is None else a - b for a, b in zip(fast_ema, slow_ema, strict=True)
    ]
    first = next(i for i, v in enumerate(line) if v is not None)
    tail = [v for v in line[first:] if v is not None]
    signal_line: list[Fraction | None] = [*([None] * first), *ema(tail, signal)]
    hist = [
        None if a is None or b is None else a - b for a, b in zip(line, signal_line, strict=True)
    ]
    return {
        "line": [text(v) for v in line],
        "signal": [text(v) for v in signal_line],
        "histogram": [text(v) for v in hist],
    }


def fractions(values: list[str]) -> list[Fraction]:
    return [F(v) for v in values]


def main() -> None:
    cases: list[dict[str, Any]] = []

    closes = ["10", "11", "12", "13", "15", "14"]
    cases.append(
        {
            "name": "sma_3",
            "indicator": "sma",
            "params": {"period": 3},
            "closes": closes,
            "expected": [text(v) for v in sma(fractions(closes), 3)],
        }
    )

    closes = ["22", "24", "23", "25", "27", "26"]
    cases.append(
        {
            "name": "ema_3",
            "indicator": "ema",
            "params": {"period": 3},
            "closes": closes,
            "expected": [text(v) for v in ema(fractions(closes), 3)],
        }
    )

    closes = ["10", "11", "10.5", "11.5", "12", "11.2", "11.8", "11.8", "11"]
    cases.append(
        {
            "name": "rsi_4",
            "indicator": "rsi",
            "params": {"period": 4},
            "closes": closes,
            "expected": [text(v) for v in rsi(fractions(closes), 4)],
        }
    )

    closes = ["5", "6", "7", "8", "9", "10"]
    cases.append(
        {
            "name": "rsi_4_only_gains",
            "indicator": "rsi",
            "params": {"period": 4},
            "closes": closes,
            "expected": [text(v) for v in rsi(fractions(closes), 4)],
        }
    )

    closes = ["5", "5", "5", "5", "5", "5"]
    cases.append(
        {
            "name": "rsi_4_flat_is_undefined",
            "indicator": "rsi",
            "params": {"period": 4},
            "closes": closes,
            "expected": [text(v) for v in rsi(fractions(closes), 4)],
        }
    )

    bars = [
        ("10", "8", "9"),
        ("11", "9", "10"),
        ("12", "9", "11"),
        ("11.5", "10", "10.5"),
        ("13", "10.5", "12"),
        ("12.5", "11", "11.5"),
    ]
    cases.append(
        {
            "name": "atr_3",
            "indicator": "atr",
            "params": {"period": 3},
            "bars": bars,
            "expected": [text(v) for v in atr([(F(h), F(low), F(c)) for h, low, c in bars], 3)],
        }
    )

    closes = ["10", "12", "11", "13", "15", "14", "16", "15"]
    cases.append(
        {
            "name": "macd_2_3_2",
            "indicator": "macd",
            "params": {"fast": 2, "slow": 3, "signal": 2},
            "closes": closes,
            "expected": macd(fractions(closes), 2, 3, 2),
        }
    )

    Path(__file__).with_name("hand_checks.json").write_text(json.dumps(cases, indent=1) + "\n")


if __name__ == "__main__":
    main()
