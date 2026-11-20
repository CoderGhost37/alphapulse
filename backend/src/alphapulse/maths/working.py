"""The working behind an indicator's latest values, for the "How was this calculated" drawer.

Each `*_working` function runs the same batch function the rules read and keeps the formula in
words, the parameters, the seed window and the last few steps with every input each step used. The
values are not rounded; the drawer rounds them for display.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType

from alphapulse.maths.core import Bar, Reading, fixed_context, require_period
from alphapulse.maths.moving import ema, macd, macd_start, sma
from alphapulse.maths.wilder import atr, rsi

STEPS = 3

type Row = tuple[dict[str, Decimal | None], Mapping[str, Decimal]]


@dataclass(frozen=True, slots=True)
class Step:
    """One bar of the recursion. `bar` is its position in the input, from 0."""

    bar: int
    outputs: Mapping[str, Decimal | None]
    inputs: Mapping[str, Decimal]


@dataclass(frozen=True, slots=True)
class SeedWindow:
    """The bars, inclusive and counted from 0, whose simple average starts a recursion."""

    first_bar: int
    last_bar: int
    description: str


@dataclass(frozen=True, slots=True)
class Working:
    """How an indicator's values were reached.

    `first_value_bar` is where the first value appears (for MACD, the first bar with all three
    outputs). `seed` is None for the SMA, which has no
    recursion. `steps` are the last few bars, oldest first, fewer when the input is shorter.
    """

    indicator: str
    formula: str
    parameters: Mapping[str, int]
    seed: SeedWindow | None
    first_value_bar: int
    steps: tuple[Step, ...]


def _working(
    indicator: str,
    formula: str,
    parameters: dict[str, int],
    seed: SeedWindow | None,
    first_value_bar: int,
    rows: Sequence[Row],
    steps: int,
) -> Working:
    if steps < 1:
        raise ValueError(f"steps must be at least 1, got {steps}")
    start = max(len(rows) - steps, 0)
    return Working(
        indicator=indicator,
        formula=formula,
        parameters=MappingProxyType(parameters),
        seed=seed,
        first_value_bar=first_value_bar,
        steps=tuple(
            Step(start + i, MappingProxyType(outputs), MappingProxyType(dict(inputs)))
            for i, (outputs, inputs) in enumerate(rows[start:])
        ),
    )


def _single(
    name: str, readings: Sequence[Reading]
) -> list[tuple[dict[str, Decimal | None], Mapping[str, Decimal]]]:
    return [({name: r.value}, r.inputs) for r in readings]


@fixed_context
def sma_working(values: Sequence[Decimal], period: int, steps: int = STEPS) -> Working:
    require_period(period)
    return _working(
        f"SMA({period})",
        f"SMA = sum of the last {period} values / {period}. "
        "No recursion: every value is the mean of its own window.",
        {"period": period},
        None,
        period - 1,
        _single("sma", sma(values, period)),
        steps,
    )


@fixed_context
def ema_working(values: Sequence[Decimal], period: int, steps: int = STEPS) -> Working:
    require_period(period)
    k = Decimal(2) / (period + 1)
    return _working(
        f"EMA({period})",
        f"EMA today = EMA yesterday + k x (value today - EMA yesterday), "
        f"with k = 2 / ({period} + 1) = {k}. "
        f"The first EMA is the simple average of the first {period} values.",
        {"period": period},
        SeedWindow(0, period - 1, f"simple average of the first {period} values"),
        period - 1,
        _single("ema", ema(values, period)),
        steps,
    )


@fixed_context
def rsi_working(closes: Sequence[Decimal], period: int = 14, steps: int = STEPS) -> Working:
    require_period(period)
    return _working(
        f"RSI({period})",
        "Change = close today - close yesterday. Gain = the change if it is up, else 0. "
        "Loss = minus the change if it is down, else 0. "
        f"Average gain and average loss start as the simple averages of the first {period} "
        f"gains and losses, then follow Wilder's smoothing: average today = "
        f"(average yesterday x {period - 1} + today's gain or loss) / {period}. "
        "RSI = 100 x average gain / (average gain + average loss), the same as "
        "100 - 100 / (1 + average gain / average loss). It is 100 when there are only gains, "
        "0 when there are only losses, and undefined (None) when both averages are 0.",
        {"period": period},
        SeedWindow(0, period, f"simple averages of the {period} changes over these closes"),
        period,
        _single("rsi", rsi(closes, period)),
        steps,
    )


@fixed_context
def atr_working(bars: Sequence[Bar], period: int = 14, steps: int = STEPS) -> Working:
    require_period(period)
    return _working(
        f"ATR({period})",
        "True range = the largest of high - low, |high - previous close| and "
        "|low - previous close|. The first bar has no previous close and no true range. "
        f"The first ATR is the simple average of the first {period} true ranges, then "
        f"ATR today = (ATR yesterday x {period - 1} + true range today) / {period} "
        "(Wilder's smoothing).",
        {"period": period},
        SeedWindow(1, period, f"simple average of the true ranges of these {period} bars"),
        period,
        _single("atr", atr(bars, period)),
        steps,
    )


@fixed_context
def macd_working(
    closes: Sequence[Decimal],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
    steps: int = STEPS,
) -> Working:
    macd_start(fast, slow, signal)
    line_from = slow - 1
    rows: list[Row] = []
    for r in macd(closes, fast, slow, signal):
        parts = {"line": r.line, "signal": r.signal, "histogram": r.histogram}
        rows.append(
            (
                {name: reading.value for name, reading in parts.items()},
                {
                    f"{name}.{key}": v
                    for name, reading in parts.items()
                    for key, v in reading.inputs.items()
                },
            )
        )
    return _working(
        f"MACD({fast}, {slow}, {signal})",
        f"MACD line = EMA({fast}) - EMA({slow}) of the close, each EMA seeded with the simple "
        f"average of its own first values. Signal = EMA({signal}) of the MACD line, seeded with "
        f"the simple average of the first {signal} line values. Histogram = line - signal.",
        {"fast": fast, "slow": slow, "signal": signal},
        SeedWindow(
            line_from,
            line_from + signal - 1,
            f"simple average of the first {signal} MACD line values starts the signal",
        ),
        line_from + signal - 1,
        rows,
        steps,
    )
