"""Helpers the rule families build on: crossovers, rolling extremes, distances, drawdown, volume."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum

from alphapulse.maths.core import (
    BadInputError,
    Reading,
    fixed_context,
    fold,
    require_finite,
    require_period,
)

ZERO = Decimal(0)


class Cross(StrEnum):
    UP = "up"
    DOWN = "down"


@dataclass(frozen=True, slots=True)
class CrossState:
    """`last_sign` is the sign of a - b at the last bar where it was not zero, 0 before that."""

    last_sign: int = 0


def cross_start() -> CrossState:
    return CrossState()


def cross_step(
    state: CrossState, a: Decimal | None, b: Decimal | None
) -> tuple[CrossState, Cross | None]:
    """Fire UP when a - b turns positive after being negative, DOWN for the reverse.

    A bar where the series touch (a - b == 0) neither fires nor resets, so touching and bouncing
    back is not a crossing, and the first sign seen only seeds the state. A None input (warm-up)
    leaves the state alone.
    """
    if a is None or b is None:
        return state, None
    require_finite(a, "a")
    require_finite(b, "b")
    diff = a - b
    sign = (diff > 0) - (diff < 0)
    if sign == 0:
        return state, None
    event = None
    if state.last_sign < 0 < sign:
        event = Cross.UP
    elif state.last_sign > 0 > sign:
        event = Cross.DOWN
    return CrossState(sign), event


@fixed_context
def crossovers(a: Sequence[Decimal | None], b: Sequence[Decimal | None]) -> list[Cross | None]:
    if len(a) != len(b):
        raise BadInputError(f"series lengths differ: {len(a)} and {len(b)}")
    return fold(lambda state, pair: cross_step(state, *pair), cross_start(), zip(a, b, strict=True))


@dataclass(frozen=True, slots=True)
class WindowState:
    """The last `window` values, oldest first."""

    window: int
    values: tuple[Decimal, ...] = ()


def window_start(window: int) -> WindowState:
    return WindowState(require_period(window, "window"))


def _extreme(
    state: WindowState, value: Decimal, pick: Callable[[tuple[Decimal, ...]], Decimal]
) -> tuple[WindowState, Reading]:
    require_finite(value, "value")
    values = (*state.values, value)[-state.window :]
    next_state = replace(state, values=values)
    window = Decimal(state.window)
    if len(values) < state.window:
        return next_state, Reading.of(
            None, input=value, window=window, bars_seen=Decimal(len(values))
        )
    return next_state, Reading.of(pick(values), input=value, window=window)


@fixed_context
def rolling_high_step(state: WindowState, value: Decimal) -> tuple[WindowState, Reading]:
    return _extreme(state, value, max)


@fixed_context
def rolling_low_step(state: WindowState, value: Decimal) -> tuple[WindowState, Reading]:
    return _extreme(state, value, min)


@fixed_context
def rolling_high(values: Sequence[Decimal], window: int) -> list[Reading]:
    """Highest of the last `window` values, None until the window is full."""
    return fold(rolling_high_step, window_start(window), values)


@fixed_context
def rolling_low(values: Sequence[Decimal], window: int) -> list[Reading]:
    """Lowest of the last `window` values, None until the window is full."""
    return fold(rolling_low_step, window_start(window), values)


@fixed_context
def distance_from(price: Decimal, reference: Decimal | None) -> Reading:
    """(price - reference) / reference. Against a 52-week high this is <= 0, against a low >= 0."""
    require_finite(price, "price")
    if reference is None:
        return Reading.of(None, price=price)
    require_finite(reference, "reference")
    if reference <= 0:
        raise BadInputError(f"reference must be positive, got {reference}")
    return Reading.of((price - reference) / reference, price=price, reference=reference)


@dataclass(frozen=True, slots=True)
class DrawdownState:
    peak: Decimal | None = None


def drawdown_start() -> DrawdownState:
    return DrawdownState()


@fixed_context
def drawdown_step(state: DrawdownState, price: Decimal) -> tuple[DrawdownState, Reading]:
    """(price - peak) / peak, where peak is the highest price seen since the series began."""
    require_finite(price, "price")
    if price <= 0:
        raise BadInputError(f"price must be positive, got {price}")
    peak = price if state.peak is None else max(state.peak, price)
    return DrawdownState(peak), Reading.of((price - peak) / peak, price=price, peak=peak)


@fixed_context
def drawdown(prices: Sequence[Decimal]) -> list[Reading]:
    return fold(drawdown_step, drawdown_start(), prices)


@fixed_context
def volume_spike_step(state: WindowState, volume: Decimal) -> tuple[WindowState, Reading]:
    """volume / mean of the previous `window` volumes, so a spike never dilutes its own baseline.

    None until `window` earlier bars exist, and None when that mean is zero.
    """
    require_finite(volume, "volume")
    if volume < 0:
        raise BadInputError(f"volume must not be negative, got {volume}")
    window = Decimal(state.window)
    next_state = replace(state, values=(*state.values, volume)[-state.window :])
    if len(state.values) < state.window:
        return next_state, Reading.of(
            None, volume=volume, window=window, bars_seen=Decimal(len(state.values))
        )
    average = sum(state.values, ZERO) / state.window
    if average == 0:
        return next_state, Reading.of(None, volume=volume, window=window, average_volume=average)
    return next_state, Reading.of(
        volume / average, volume=volume, window=window, average_volume=average
    )


@fixed_context
def volume_spike(volumes: Sequence[Decimal], window: int = 20) -> list[Reading]:
    return fold(volume_spike_step, window_start(window), volumes)
