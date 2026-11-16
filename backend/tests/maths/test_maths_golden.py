from collections.abc import Callable, Sequence
from decimal import Decimal

import pytest
from maths_fixtures import (
    TOLERANCE,
    bars,
    closes,
    highs,
    lows,
    max_abs_diff,
    reference,
    reference_cross,
)

from alphapulse.maths import (
    Reading,
    atr,
    crossovers,
    distance_from,
    drawdown,
    ema,
    macd,
    rolling_high,
    rolling_low,
    rsi,
    sma,
)

Values = list[Decimal | None]


def values(readings: Sequence[Reading]) -> Values:
    return [r.value for r in readings]


def test_the_fixture_is_long_enough_to_exercise_every_window() -> None:
    assert len(closes()) >= 300


@pytest.mark.parametrize("period", [5, 20, 50])
def test_sma_matches_talib(period: int) -> None:
    actual = values(sma(closes(), period))
    assert max_abs_diff(actual, reference(f"sma_{period}")) < TOLERANCE


@pytest.mark.parametrize("period", [9, 21, 50])
def test_ema_matches_talib(period: int) -> None:
    actual = values(ema(closes(), period))
    assert max_abs_diff(actual, reference(f"ema_{period}")) < TOLERANCE


@pytest.mark.parametrize("period", [7, 14])
def test_wilder_rsi_matches_talib(period: int) -> None:
    actual = values(rsi(closes(), period))
    assert max_abs_diff(actual, reference(f"rsi_{period}")) < TOLERANCE


@pytest.mark.parametrize("period", [5, 14])
def test_wilder_atr_matches_talib(period: int) -> None:
    actual = values(atr(bars(), period))
    assert max_abs_diff(actual, reference(f"atr_{period}")) < TOLERANCE


@pytest.mark.parametrize(("fast", "slow", "signal"), [(12, 26, 9), (5, 13, 4)])
def test_macd_matches_talib_ema_composition(fast: int, slow: int, signal: int) -> None:
    tag = f"{fast}_{slow}_{signal}"
    readings = macd(closes(), fast, slow, signal)
    assert (
        max_abs_diff(values([r.line for r in readings]), reference(f"macd_line_{tag}")) < TOLERANCE
    )
    assert (
        max_abs_diff(values([r.signal for r in readings]), reference(f"macd_signal_{tag}"))
        < TOLERANCE
    )
    assert (
        max_abs_diff(values([r.histogram for r in readings]), reference(f"macd_hist_{tag}"))
        < TOLERANCE
    )


@pytest.mark.parametrize(
    ("column", "window", "series", "fn"),
    [
        ("rolling_high_20", 20, highs, rolling_high),
        ("rolling_high_252", 252, highs, rolling_high),
        ("rolling_low_252", 252, lows, rolling_low),
    ],
)
def test_rolling_extremes_match_talib(
    column: str,
    window: int,
    series: Callable[[], list[Decimal]],
    fn: Callable[[list[Decimal], int], list[Reading]],
) -> None:
    actual = values(fn(series(), window))
    assert max_abs_diff(actual, reference(column)) == 0


def test_drawdown_matches_numpy_running_peak() -> None:
    actual = values(drawdown(closes()))
    assert max_abs_diff(actual, reference("drawdown")) < TOLERANCE


def test_crossovers_match_numpy_sign_changes_of_the_ema_difference() -> None:
    fast = values(ema(closes(), 9))
    slow = values(ema(closes(), 21))
    expected = reference_cross("cross_ema_9_21")
    assert crossovers(fast, slow) == expected
    assert sum(e is not None for e in expected) >= 3


def test_distance_from_the_52_week_high_uses_the_rolling_high() -> None:
    closes_ = closes()
    highs_52 = values(rolling_high(highs(), 252))
    last = distance_from(closes_[-1], highs_52[-1])
    reference_high = reference("rolling_high_252")[-1]
    assert reference_high is not None
    expected = (closes_[-1] - reference_high) / reference_high
    assert last.value is not None
    assert abs(last.value - expected) < TOLERANCE
