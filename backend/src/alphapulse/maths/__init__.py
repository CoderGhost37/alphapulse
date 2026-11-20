"""Pure maths for the rules engine and the Holdings screen: indicators and XIRR.

Numeric type. Everything is computed in `decimal.Decimal` under one fixed context (`core.CONTEXT`:
28 significant digits, round half even, traps on invalid operation, division by zero and
overflow). Prices arrive as `Decimal`, so no value is ever converted to float. Float was rejected
for three reasons. A Decimal state can be stored and restored exactly (the live feed resumes from
persisted state). Batch and incremental forms are then equal bit for bit, because both run the same
Decimal operations in the same order. And results do not depend on the platform's libm. Only
the four arithmetic operations and, for XIRR, the correctly rounded `exp` and `ln` are used. Each
public function enters `CONTEXT` itself, so the caller's ambient decimal context cannot change a
result.

Results are not rounded beyond that 28-digit context. Rounding for display is the UI's job. XIRR
rates are the one exception and are quantised to 1e-10 (see `xirr`).

Result shape. Indicator functions return `Reading` objects, one per input bar, in order. A
`Reading` carries `value` (None during warm-up, never 0) and `inputs`, a mapping of every named
quantity the last step used (the bar, the previous state, the parameters), which the "How was this
calculated" drawer lists. `sma_working` and its siblings (`working.py`) gather the formula in words,
the parameters, the seed window and the last few readings into one `Working` for that drawer. MACD
returns a `MacdReading` holding three `Reading`s. Crossovers return `Cross.UP`, `Cross.DOWN` or None
per bar.

Incremental form. Each indicator has an immutable state dataclass, `<name>_start(...)` and
`<name>_step(state, bar) -> (state, reading)`. The batch function is `fold` of the step, so the two
forms cannot drift apart.

Bars. The functions see bars by position and have no timestamps. A missing bar (a gap) cannot be
detected here and would silently shift every window, so the caller that owns the exchange calendar
must reject or backfill gaps before feeding bars. What the package can detect, it rejects with
`BadInputError`: NaN or infinite values, a bar whose close is outside its high and low, a
non-positive reference price, negative volume, and mismatched series lengths.
"""

from alphapulse.maths.core import CONTEXT, BadInputError, Bar, Reading
from alphapulse.maths.moving import (
    EmaState,
    MacdReading,
    MacdState,
    SmaState,
    ema,
    ema_start,
    ema_step,
    macd,
    macd_start,
    macd_step,
    sma,
    sma_start,
    sma_step,
)
from alphapulse.maths.signals import (
    Cross,
    CrossState,
    DrawdownState,
    WindowState,
    cross_start,
    cross_step,
    crossovers,
    distance_from,
    drawdown,
    drawdown_start,
    drawdown_step,
    rolling_high,
    rolling_high_step,
    rolling_low,
    rolling_low_step,
    volume_spike,
    volume_spike_step,
    window_start,
)
from alphapulse.maths.wilder import (
    AtrState,
    RsiState,
    atr,
    atr_start,
    atr_step,
    rsi,
    rsi_start,
    rsi_step,
)
from alphapulse.maths.working import (
    SeedWindow,
    Step,
    Working,
    atr_working,
    ema_working,
    macd_working,
    rsi_working,
    sma_working,
)
from alphapulse.maths.xirr import (
    CashFlow,
    XirrConverged,
    XirrMultipleRoots,
    XirrNoRoot,
    XirrNoSignChange,
    XirrResult,
    xirr,
)

__all__ = [
    "CONTEXT",
    "AtrState",
    "BadInputError",
    "Bar",
    "CashFlow",
    "Cross",
    "CrossState",
    "DrawdownState",
    "EmaState",
    "MacdReading",
    "MacdState",
    "Reading",
    "RsiState",
    "SeedWindow",
    "SmaState",
    "Step",
    "WindowState",
    "Working",
    "XirrConverged",
    "XirrMultipleRoots",
    "XirrNoRoot",
    "XirrNoSignChange",
    "XirrResult",
    "atr",
    "atr_start",
    "atr_step",
    "atr_working",
    "cross_start",
    "cross_step",
    "crossovers",
    "distance_from",
    "drawdown",
    "drawdown_start",
    "drawdown_step",
    "ema",
    "ema_start",
    "ema_step",
    "ema_working",
    "macd",
    "macd_start",
    "macd_step",
    "macd_working",
    "rolling_high",
    "rolling_high_step",
    "rolling_low",
    "rolling_low_step",
    "rsi",
    "rsi_start",
    "rsi_step",
    "rsi_working",
    "sma",
    "sma_start",
    "sma_step",
    "sma_working",
    "volume_spike",
    "volume_spike_step",
    "window_start",
    "xirr",
]
