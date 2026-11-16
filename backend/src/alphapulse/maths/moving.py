"""SMA, EMA and MACD, each as a state, a one-bar step and a batch fold over the step."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from alphapulse.maths.core import (
    Reading,
    fixed_context,
    fold,
    require_finite,
    require_period,
)

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class SmaState:
    period: int
    window: tuple[Decimal, ...] = ()


def sma_start(period: int) -> SmaState:
    return SmaState(require_period(period))


@fixed_context
def sma_step(state: SmaState, value: Decimal) -> tuple[SmaState, Reading]:
    require_finite(value, "value")
    window = (*state.window, value)[-state.period :]
    next_state = replace(state, window=window)
    if len(window) < state.period:
        return next_state, Reading.of(
            None, input=value, period=Decimal(state.period), bars_seen=Decimal(len(window))
        )
    total = sum(window, ZERO)
    return next_state, Reading.of(
        total / state.period, input=value, period=Decimal(state.period), window_sum=total
    )


@fixed_context
def sma(values: Sequence[Decimal], period: int) -> list[Reading]:
    return fold(sma_step, sma_start(period), values)


@dataclass(frozen=True, slots=True)
class EmaState:
    """`seed_sum` accumulates the first `period` inputs, then `value` carries the EMA."""

    period: int
    count: int = 0
    seed_sum: Decimal = ZERO
    value: Decimal | None = None


def ema_start(period: int) -> EmaState:
    return EmaState(require_period(period))


@fixed_context
def ema_step(state: EmaState, value: Decimal) -> tuple[EmaState, Reading]:
    require_finite(value, "value")
    period = Decimal(state.period)
    count = state.count + 1
    if state.value is None:
        seed_sum = state.seed_sum + value
        if count < state.period:
            return EmaState(state.period, count, seed_sum), Reading.of(
                None, input=value, period=period, bars_seen=Decimal(count)
            )
        seed = seed_sum / state.period
        return EmaState(state.period, count, seed_sum, seed), Reading.of(
            seed, input=value, period=period, seed_sum=seed_sum
        )
    k = Decimal(2) / (state.period + 1)
    ema_value = state.value + k * (value - state.value)
    return EmaState(state.period, count, state.seed_sum, ema_value), Reading.of(
        ema_value, input=value, period=period, k=k, previous_ema=state.value
    )


@fixed_context
def ema(values: Sequence[Decimal], period: int) -> list[Reading]:
    return fold(ema_step, ema_start(period), values)


@dataclass(frozen=True, slots=True)
class MacdState:
    fast: EmaState
    slow: EmaState
    signal: EmaState


@dataclass(frozen=True, slots=True)
class MacdReading:
    line: Reading
    signal: Reading
    histogram: Reading


def macd_start(fast: int = 12, slow: int = 26, signal: int = 9) -> MacdState:
    require_period(fast, "fast")
    require_period(slow, "slow")
    require_period(signal, "signal")
    if fast >= slow:
        raise ValueError(f"fast period {fast} must be below slow period {slow}")
    return MacdState(ema_start(fast), ema_start(slow), ema_start(signal))


@fixed_context
def macd_step(state: MacdState, close: Decimal) -> tuple[MacdState, MacdReading]:
    fast_state, fast = ema_step(state.fast, close)
    slow_state, slow = ema_step(state.slow, close)
    if fast.value is None or slow.value is None:
        none = Reading.of(None, close=close)
        return MacdState(fast_state, slow_state, state.signal), MacdReading(none, none, none)

    line_value = fast.value - slow.value
    line = Reading.of(line_value, close=close, fast_ema=fast.value, slow_ema=slow.value)
    signal_state, signal = ema_step(state.signal, line_value)
    if signal.value is None:
        histogram = Reading.of(None, macd_line=line_value)
    else:
        histogram = Reading.of(
            line_value - signal.value, macd_line=line_value, signal_line=signal.value
        )
    return MacdState(fast_state, slow_state, signal_state), MacdReading(line, signal, histogram)


@fixed_context
def macd(
    closes: Sequence[Decimal], fast: int = 12, slow: int = 26, signal: int = 9
) -> list[MacdReading]:
    return fold(macd_step, macd_start(fast, slow, signal), closes)
