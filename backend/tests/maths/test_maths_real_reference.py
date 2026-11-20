"""Indicators on real stored closes agree with an independent pandas implementation.

`fixtures/real_bars.csv` is the latest 300 stored sessions to 18 Nov 2026 for RELIANCE, HDFCBANK
and the Nifty 500 index, read from Upstox's stored daily bars (split- and bonus-adjusted, as
stored). `fixtures/real_reference.csv` is what `fixtures/generate_real_reference.py` computes from
them with pandas' rolling means and `ewm`.

pandas seeds an EWM with the first value, not the simple average of the first n values used here.
The script feeds pandas that average as its first value, so there is no warm-up difference: every
None lines up with an empty reference cell and every value agrees from the first defined bar. The
only difference left is float64 rounding in pandas against 28 significant digits here. That
rounding happens on price-sized numbers (MACD subtracts two EMAs near the price), so the tolerance
is 1e-12 of the bar's close: under 3e-8 for the Nifty 500 near 23,000. The worst seen is about
4e-15 of the close, in the EMA(200).
"""

import csv
from decimal import Decimal
from functools import cache

import pytest
from maths_fixtures import FIXTURES

from alphapulse.maths import Bar, Reading, atr, ema, macd, rsi, sma

OF_CLOSE = Decimal("1e-12")
SERIES = ("RELIANCE", "HDFCBANK", "NIFTY 500")

Rows = tuple[dict[str, str], ...]


@cache
def _rows(name: str) -> dict[str, Rows]:
    with (FIXTURES / name).open(newline="") as f:
        rows = tuple(csv.DictReader(f))
    return {series: tuple(r for r in rows if r["series"] == series) for series in SERIES}


def bars(series: str) -> Rows:
    return _rows("real_bars.csv")[series]


def reference(series: str, column: str) -> list[Decimal | None]:
    return [Decimal(r[column]) if r[column] else None for r in _rows("real_reference.csv")[series]]


def closes(series: str) -> list[Decimal]:
    return [Decimal(r["close"]) for r in bars(series)]


def worst_of_close(series: str, column: str) -> Decimal:
    """The largest difference from the reference, as a fraction of that bar's close."""
    actual, expected = computed(series)[column], reference(series, column)
    assert len(actual) == len(expected)
    worst = Decimal(0)
    for i, (a, e, close) in enumerate(zip(actual, expected, closes(series), strict=True)):
        assert (a is None) == (e is None), f"warm-up differs at bar {i}: {a} vs {e}"
        if a is not None and e is not None:
            worst = max(worst, abs(a - e) / close)
    return worst


def values(readings: list[Reading]) -> list[Decimal | None]:
    return [r.value for r in readings]


@cache
def computed(series: str) -> dict[str, list[Decimal | None]]:
    c = closes(series)
    ohlc = [Bar(Decimal(r["high"]), Decimal(r["low"]), Decimal(r["close"])) for r in bars(series)]
    m = macd(c, 12, 26, 9)
    return {
        "sma_20": values(sma(c, 20)),
        "sma_200": values(sma(c, 200)),
        "ema_20": values(ema(c, 20)),
        "ema_200": values(ema(c, 200)),
        "rsi_14": values(rsi(c, 14)),
        "atr_14": values(atr(ohlc, 14)),
        "macd_line": values([r.line for r in m]),
        "macd_signal": values([r.signal for r in m]),
        "macd_hist": values([r.histogram for r in m]),
    }


COLUMNS = (
    "sma_20",
    "sma_200",
    "ema_20",
    "ema_200",
    "rsi_14",
    "atr_14",
    "macd_line",
    "macd_signal",
    "macd_hist",
)


def test_the_fixture_holds_300_real_sessions_per_series() -> None:
    for series in SERIES:
        days = [r["day"] for r in bars(series)]
        assert len(days) == 300
        assert days == sorted(days)
        assert days[-1] == "2026-11-18"


@pytest.mark.parametrize("series", SERIES)
@pytest.mark.parametrize("column", COLUMNS)
def test_real_closes_match_pandas(series: str, column: str) -> None:
    assert worst_of_close(series, column) < OF_CLOSE


def test_the_reference_values_are_not_trivial() -> None:
    # Guards against a fixture of empty or constant columns that would agree with anything.
    def find(column: str) -> list[Decimal]:
        return [v for v in reference("RELIANCE", column) if v is not None]

    assert len(find("sma_200")) == 101
    assert len(set(find("rsi_14"))) > 250
    assert min(find("macd_hist")) < 0 < max(find("macd_hist"))
