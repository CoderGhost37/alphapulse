from decimal import Decimal

import pytest

from alphapulse.maths import (
    BadInputError,
    Bar,
    Cross,
    atr,
    cross_start,
    cross_step,
    crossovers,
    distance_from,
    drawdown,
    ema,
    macd,
    rolling_high,
    rolling_low,
    rsi,
    sma,
    volume_spike,
)

D = Decimal


def decimals(*values: str | int) -> list[Decimal]:
    return [D(v) for v in values]


def test_series_shorter_than_the_warm_up_return_none_never_zero() -> None:
    closes = decimals(10, 11, 12)
    bars = [Bar(D(c) + 1, D(c) - 1, D(c)) for c in closes]
    assert [r.value for r in sma(closes, 5)] == [None] * 3
    assert [r.value for r in ema(closes, 5)] == [None] * 3
    assert [r.value for r in rsi(closes, 3)] == [None] * 3
    assert [r.value for r in atr(bars, 3)] == [None] * 3
    short = macd(closes, 2, 4, 2)
    assert [r.line.value for r in short] == [None] * 3
    assert [r.signal.value for r in macd(closes, 2, 3, 2)] == [None] * 3
    assert [r.histogram.value for r in macd(closes, 2, 3, 2)] == [None] * 3


def test_empty_input_gives_empty_output() -> None:
    assert sma([], 3) == ema([], 3) == rsi([], 3) == atr([], 3) == []
    assert macd([], 2, 3, 2) == []
    assert crossovers([], []) == []


def test_the_first_value_appears_exactly_at_the_documented_index() -> None:
    closes = [D(100 + i % 7) for i in range(80)]
    bars = [Bar(c + 1, c - 1, c) for c in closes]

    def first(values: list[Decimal | None]) -> int:
        return next(i for i, v in enumerate(values) if v is not None)

    assert first([r.value for r in sma(closes, 10)]) == 9
    assert first([r.value for r in ema(closes, 10)]) == 9
    assert first([r.value for r in rsi(closes, 14)]) == 14
    assert first([r.value for r in atr(bars, 14)]) == 14
    readings = macd(closes, 12, 26, 9)
    assert first([r.line.value for r in readings]) == 25
    assert first([r.signal.value for r in readings]) == 33
    assert first([r.histogram.value for r in readings]) == 33


def test_rsi_with_no_losses_is_100_with_no_gains_is_0_and_flat_is_undefined() -> None:
    assert [r.value for r in rsi(decimals(1, 2, 3, 4, 5), 3)][-1] == 100
    assert [r.value for r in rsi(decimals(5, 4, 3, 2, 1), 3)][-1] == 0
    assert [r.value for r in rsi(decimals(5, 5, 5, 5, 5), 3)] == [None] * 5


def test_rsi_recovers_after_a_flat_start() -> None:
    values = [r.value for r in rsi(decimals(5, 5, 5, 5, 6, 5), 3)]
    assert values[3] is None
    assert values[4] is not None
    assert values[4] > 0


def test_a_reading_carries_the_inputs_the_drawer_needs() -> None:
    reading = ema(decimals(22, 24, 23, 25), 3)[3]
    assert dict(reading.inputs) == {
        "input": D(25),
        "period": D(3),
        "k": D("0.5"),
        "previous_ema": D(23),
    }
    seed = ema(decimals(22, 24, 23), 3)[2]
    assert dict(seed.inputs)["seed_sum"] == 69
    gain = rsi(decimals(10, 11, 10, 12, 13), 3)[4]
    assert set(gain.inputs) >= {"close", "change", "gain", "loss", "avg_gain", "avg_loss"}
    warming = sma(decimals(1, 2), 5)[1]
    assert warming.value is None
    assert dict(warming.inputs)["bars_seen"] == 2


def test_readings_are_immutable() -> None:
    reading = sma(decimals(1, 2, 3), 2)[2]
    with pytest.raises(AttributeError):
        reading.value = D(0)  # type: ignore[misc]
    with pytest.raises(TypeError):
        reading.inputs["period"] = D(0)  # type: ignore[index]


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_values_are_rejected_rather_than_propagated(bad: str) -> None:
    with pytest.raises(BadInputError):
        sma([*decimals(1, 2), D(bad)], 2)
    with pytest.raises(BadInputError):
        rsi([*decimals(1, 2), D(bad)], 2)
    with pytest.raises(BadInputError):
        Bar(D(bad), D(1), D(1))


def test_a_bar_whose_close_is_outside_its_range_is_rejected() -> None:
    with pytest.raises(BadInputError):
        Bar(D(10), D(9), D(11))
    with pytest.raises(BadInputError):
        Bar(D(9), D(10), D(9))


def test_bad_parameters_are_rejected() -> None:
    with pytest.raises(BadInputError):
        sma(decimals(1), 0)
    with pytest.raises(ValueError, match="below slow"):
        macd(decimals(1), 26, 12, 9)
    with pytest.raises(BadInputError):
        crossovers(decimals(1, 2), decimals(1))
    with pytest.raises(BadInputError):
        distance_from(D(10), D(0))
    with pytest.raises(BadInputError):
        drawdown(decimals(10, 0))
    with pytest.raises(BadInputError):
        volume_spike(decimals(10, -1), 1)


def test_ema_of_a_known_series_seeds_with_the_sma_of_the_first_n() -> None:
    assert [r.value for r in ema(decimals(22, 24, 23, 25, 27, 26), 3)] == [
        None,
        None,
        D(23),
        D(24),
        D("25.5"),
        D("25.75"),
    ]


def test_crossover_fires_once_per_crossing_and_gives_the_direction() -> None:
    a = decimals(1, 2, 3, 4, 3, 2, 1, 2)
    b = decimals(3, 3, 3, 3, 3, 3, 3, 3)
    assert crossovers(a, b) == [None, None, None, Cross.UP, None, Cross.DOWN, None, None]


def test_touching_without_crossing_does_not_fire() -> None:
    a = decimals(1, 3, 2, 3, 4)
    b = decimals(2, 2, 2, 2, 2)
    assert crossovers(a, b) == [None, Cross.UP, None, None, None]
    touch = crossovers(decimals(3, 2, 3), decimals(2, 2, 2))
    assert touch == [None, None, None]


def test_crossing_through_a_touch_fires_on_the_first_bar_beyond() -> None:
    assert crossovers(decimals(1, 2, 3), decimals(2, 2, 2)) == [None, None, Cross.UP]


def test_the_first_bars_only_seed_the_crossover_state() -> None:
    assert crossovers(decimals(5, 6), decimals(1, 1)) == [None, None]
    assert crossovers([None, None, D(1), D(3)], [None, D(2), D(2), D(2)]) == [
        None,
        None,
        None,
        Cross.UP,
    ]


def test_crossover_step_matches_the_batch() -> None:
    a = decimals(1, 4, 1, 4)
    b = decimals(2, 2, 2, 2)
    state, out = cross_start(), []
    for x, y in zip(a, b, strict=True):
        state, event = cross_step(state, x, y)
        out.append(event)
    assert out == crossovers(a, b)


def test_rolling_extremes_wait_for_a_full_window() -> None:
    values = decimals(5, 3, 8, 1, 9)
    assert [r.value for r in rolling_high(values, 3)] == [None, None, D(8), D(8), D(9)]
    assert [r.value for r in rolling_low(values, 3)] == [None, None, D(3), D(1), D(1)]


def test_distance_from_a_reference() -> None:
    assert distance_from(D(90), D(100)).value == D("-0.1")
    assert distance_from(D(110), D(100)).value == D("0.1")
    pending = distance_from(D(90), None)
    assert pending.value is None


def test_drawdown_is_zero_at_a_new_peak_and_negative_below_it() -> None:
    readings = drawdown(decimals(100, 110, 99, 120, 108))
    assert [r.value for r in readings] == [D(0), D(0), D("-0.1"), D(0), D("-0.1")]
    assert dict(readings[2].inputs)["peak"] == 110


def test_volume_spike_compares_with_the_previous_bars_only() -> None:
    readings = volume_spike(decimals(100, 100, 100, 400, 100), 3)
    assert [r.value for r in readings] == [None, None, None, D(4), D("0.5")]
    assert dict(readings[3].inputs)["average_volume"] == 100


def test_volume_spike_is_undefined_after_a_run_of_zero_volume() -> None:
    assert [r.value for r in volume_spike(decimals(0, 0, 5), 2)] == [None, None, None]


def test_a_period_of_one_follows_each_bar() -> None:
    closes = decimals(10, 11, 10, 10)
    assert [r.value for r in sma(closes, 1)] == closes
    # EMA(1): k = 2 / (1 + 1) = 1, so each value replaces the last.
    assert [r.value for r in ema(closes, 1)] == closes
    # RSI(1) sees one change: up is 100, down is 0, none is undefined.
    assert [r.value for r in rsi(closes, 1)] == [None, D(100), D(0), None]
    # ATR(1) is each bar's true range: max(12 - 10, |12 - 10|, |10 - 10|) = 2,
    # then max(13 - 8, |13 - 11|, |8 - 11|) = 5.
    bars = [Bar(D(11), D(9), D(10)), Bar(D(12), D(10), D(11)), Bar(D(13), D(8), D(9))]
    assert [r.value for r in atr(bars, 1)] == [None, D(2), D(5)]
