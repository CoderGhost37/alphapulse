from collections.abc import Callable
from decimal import Decimal

import pytest

from alphapulse.maths import (
    Bar,
    SeedWindow,
    Working,
    atr_working,
    ema_working,
    macd_working,
    rsi_working,
    sma_working,
)

D = Decimal


def decimals(*values: str | int) -> list[Decimal]:
    return [D(v) for v in values]


def test_ema_working_shows_the_seed_and_the_last_steps_with_their_inputs() -> None:
    # EMA(3), k = 2 / (3 + 1) = 0.5. Seed at bar 2: (22 + 24 + 23) / 3 = 23.
    # Bar 3: 23 + 0.5 x (25 - 23) = 24. Bar 4: 24 + 0.5 x (27 - 24) = 25.5.
    # Bar 5: 25.5 + 0.5 x (26 - 25.5) = 25.75.
    working = ema_working(decimals(22, 24, 23, 25, 27, 26), 3)

    assert working.indicator == "EMA(3)"
    assert "k = 2 / (3 + 1) = 0.5" in working.formula
    assert "simple average of the first 3 values" in working.formula
    assert dict(working.parameters) == {"period": 3}
    assert working.seed == SeedWindow(0, 2, "simple average of the first 3 values")
    assert working.first_value_bar == 2
    assert [(s.bar, dict(s.outputs)) for s in working.steps] == [
        (3, {"ema": D(24)}),
        (4, {"ema": D("25.5")}),
        (5, {"ema": D("25.75")}),
    ]
    assert dict(working.steps[-1].inputs) == {
        "input": D(26),
        "period": D(3),
        "k": D("0.5"),
        "previous_ema": D("25.5"),
    }


def test_the_seed_step_carries_the_seed_sum() -> None:
    working = ema_working(decimals(22, 24, 23), 3, steps=1)
    (step,) = working.steps
    assert step.bar == 2
    assert dict(step.outputs) == {"ema": D(23)}
    assert dict(step.inputs)["seed_sum"] == D(69)


def test_rsi_working_states_the_flat_window_value() -> None:
    working = rsi_working(decimals(5, 5, 5, 5), 3)
    assert "undefined (None) when both averages are 0" in working.formula
    assert working.steps[-1].outputs["rsi"] is None
    assert working.seed == SeedWindow(0, 3, "simple averages of the 3 changes over these closes")


def test_macd_working_keeps_the_inputs_of_all_three_parts() -> None:
    closes = [D(100 + (i * 7) % 11) for i in range(40)]
    working = macd_working(closes, 3, 6, 4, steps=2)
    assert working.parameters == {"fast": 3, "slow": 6, "signal": 4}
    assert working.seed == SeedWindow(
        5, 8, "simple average of the first 4 MACD line values starts the signal"
    )
    assert working.first_value_bar == 8
    last = working.steps[-1]
    assert last.bar == 39
    assert set(last.outputs) == {"line", "signal", "histogram"}
    line, signal, histogram = (last.outputs[k] for k in ("line", "signal", "histogram"))
    assert line is not None and signal is not None
    assert histogram == line - signal
    assert last.inputs["line.close"] == closes[-1]
    assert last.inputs["line.fast_ema"] - last.inputs["line.slow_ema"] == line
    assert last.inputs["signal.input"] == line
    assert last.inputs["histogram.signal_line"] == signal


def test_steps_stop_at_the_start_of_a_short_input() -> None:
    working = sma_working(decimals(1, 2), 5, steps=3)
    assert [(s.bar, s.outputs["sma"]) for s in working.steps] == [(0, None), (1, None)]
    assert working.seed is None
    assert sma_working([], 5).steps == ()


Explain = Callable[[list[Decimal], int], Working]


@pytest.mark.parametrize(
    "explain",
    [
        lambda c, n: sma_working(c, n, steps=len(c)),
        lambda c, n: ema_working(c, n, steps=len(c)),
        lambda c, n: rsi_working(c, n, steps=len(c)),
        lambda c, n: atr_working([Bar(x + 1, x - 1, x) for x in c], n, steps=len(c)),
        lambda c, n: macd_working(c, n, n + 3, 2, steps=len(c)),
    ],
    ids=["sma", "ema", "rsi", "atr", "macd"],
)
def test_the_first_value_appears_at_the_stated_bar_and_the_seed_ends_there(
    explain: Explain,
) -> None:
    closes = [D(100 + (i * 5) % 9) for i in range(30)]
    working = explain(closes, 4)
    defined = [s.bar for s in working.steps if all(v is not None for v in s.outputs.values())]
    assert defined[0] == working.first_value_bar
    if working.seed is not None:
        assert working.seed.last_bar == working.first_value_bar


def test_bad_parameters_are_rejected() -> None:
    with pytest.raises(ValueError, match="steps"):
        ema_working(decimals(1, 2), 1, steps=0)
    with pytest.raises(ValueError, match="period"):
        rsi_working(decimals(1, 2), 0)
    with pytest.raises(ValueError, match="below slow"):
        macd_working(decimals(1, 2), 26, 12, 9)
