"""Wilder RSI and ATR, each seeded with a simple average of the first `period` changes."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from alphapulse.maths.core import (
    Bar,
    Reading,
    fixed_context,
    fold,
    require_finite,
    require_period,
)

ZERO = Decimal(0)
HUNDRED = Decimal(100)


@dataclass(frozen=True, slots=True)
class RsiState:
    """`gain_sum` and `loss_sum` accumulate the seed window, then the averages carry the state."""

    period: int
    prev_close: Decimal | None = None
    changes: int = 0
    gain_sum: Decimal = ZERO
    loss_sum: Decimal = ZERO
    avg_gain: Decimal | None = None
    avg_loss: Decimal | None = None


def rsi_start(period: int = 14) -> RsiState:
    return RsiState(require_period(period))


@fixed_context
def rsi_step(state: RsiState, close: Decimal) -> tuple[RsiState, Reading]:
    require_finite(close, "close")
    period = Decimal(state.period)
    if state.prev_close is None:
        return RsiState(state.period, close), Reading.of(None, close=close, period=period)

    change = close - state.prev_close
    gain = max(change, ZERO)
    loss = max(-change, ZERO)
    changes = state.changes + 1
    if state.avg_gain is None or state.avg_loss is None:
        gain_sum = state.gain_sum + gain
        loss_sum = state.loss_sum + loss
        if changes < state.period:
            return RsiState(state.period, close, changes, gain_sum, loss_sum), Reading.of(
                None, close=close, period=period, changes_seen=Decimal(changes)
            )
        avg_gain = gain_sum / state.period
        avg_loss = loss_sum / state.period
    else:
        gain_sum, loss_sum = state.gain_sum, state.loss_sum
        avg_gain = (state.avg_gain * (state.period - 1) + gain) / state.period
        avg_loss = (state.avg_loss * (state.period - 1) + loss) / state.period

    next_state = RsiState(state.period, close, changes, gain_sum, loss_sum, avg_gain, avg_loss)
    total = avg_gain + avg_loss
    value = None if total == 0 else HUNDRED * avg_gain / total
    reading = Reading.of(
        value,
        close=close,
        period=period,
        change=change,
        gain=gain,
        loss=loss,
        avg_gain=avg_gain,
        avg_loss=avg_loss,
    )
    return next_state, reading


@fixed_context
def rsi(closes: Sequence[Decimal], period: int = 14) -> list[Reading]:
    return fold(rsi_step, rsi_start(period), closes)


@dataclass(frozen=True, slots=True)
class AtrState:
    period: int
    prev_close: Decimal | None = None
    count: int = 0
    tr_sum: Decimal = ZERO
    atr: Decimal | None = None


def atr_start(period: int = 14) -> AtrState:
    return AtrState(require_period(period))


@fixed_context
def atr_step(state: AtrState, bar: Bar) -> tuple[AtrState, Reading]:
    period = Decimal(state.period)
    if state.prev_close is None:
        return AtrState(state.period, bar.close), Reading.of(
            None, high=bar.high, low=bar.low, close=bar.close, period=period
        )

    true_range = max(
        bar.high - bar.low, abs(bar.high - state.prev_close), abs(bar.low - state.prev_close)
    )
    count = state.count + 1
    if state.atr is None:
        tr_sum = state.tr_sum + true_range
        if count < state.period:
            return AtrState(state.period, bar.close, count, tr_sum), Reading.of(
                None, true_range=true_range, period=period, true_ranges_seen=Decimal(count)
            )
        atr_value = tr_sum / state.period
        return AtrState(state.period, bar.close, count, tr_sum, atr_value), Reading.of(
            atr_value,
            true_range=true_range,
            period=period,
            previous_close=state.prev_close,
            seed_sum=tr_sum,
        )
    atr_value = (state.atr * (state.period - 1) + true_range) / state.period
    return AtrState(state.period, bar.close, count, state.tr_sum, atr_value), Reading.of(
        atr_value,
        true_range=true_range,
        period=period,
        previous_close=state.prev_close,
        previous_atr=state.atr,
    )


@fixed_context
def atr(bars: Sequence[Bar], period: int = 14) -> list[Reading]:
    return fold(atr_step, atr_start(period), bars)
