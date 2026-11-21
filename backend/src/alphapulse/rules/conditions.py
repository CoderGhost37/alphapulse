"""What a rule can look for in a name's daily bars, one model per condition.

Each condition reads the whole stored history once (`Condition.checks`), so an EMA or a Wilder
average carries its full seed, and then answers for any session by position: a trigger (the
condition occurred on that session), a re-arm (its own clearing criterion) or quiet. The engine
turns those answers into fired, cooling down and armed, so a condition never decides whether it
has fired before.

Crossing conditions trigger only on the crossing session and re-arm on the opposite crossing.
Level conditions trigger on every session where they hold and re-arm on every session where they
do not; the engine fires once and waits for the re-arm. A session still warming up is quiet with
the reason.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from alphapulse.maths import (
    Cross,
    Reading,
    crossovers,
    ema,
    macd,
    rolling_high,
    rolling_low,
    rsi,
    volume_spike,
)
from alphapulse.maths.core import fixed_context
from alphapulse.models.enums import RuleCondition
from alphapulse.rules.evidence import (
    Comparison,
    Data,
    Evidence,
    Figure,
    Relation,
    Unit,
)
from alphapulse.rules.evidence import Reading as Shown
from alphapulse.stored_bars import DailyBar

HUNDRED = Decimal(100)
SESSIONS_IN_52_WEEKS = 252


class SignalKind(StrEnum):
    TRIGGER = "trigger"
    REARM = "rearm"
    QUIET = "quiet"


@dataclass(frozen=True, slots=True)
class Check:
    """The condition on one session. `evidence` is built only when asked, because most sessions
    never need it; it is None while warming up, and `reason` says why.
    """

    signal: SignalKind
    evidence: Callable[[], Evidence] | None
    reason: str | None = None


Checks = Callable[[int], Check]


class Direction(StrEnum):
    UP = "up"
    DOWN = "down"


class Extreme(StrEnum):
    HIGH = "high"
    LOW = "low"


class RsiZone(StrEnum):
    OVERSOLD = "oversold"
    OVERBOUGHT = "overbought"


Period = Annotated[int, Field(ge=1, le=500)]
Percent = Annotated[Decimal, Field(gt=0, lt=100, allow_inf_nan=False)]


def _too_few(name: str, needed: int, stored: int) -> str:
    return f"{name} needs {needed} sessions; {stored} {'is' if stored == 1 else 'are'} stored."


def _known(reading: Reading) -> Decimal:
    if reading.value is None:
        raise RuntimeError("a reading used for evidence has no value")
    return reading.value


def _shown(label: str, bar: DailyBar, reading: Reading, unit: Unit) -> Shown:
    return Shown(
        label=label, day=bar.day, value=_known(reading), unit=unit, inputs=dict(reading.inputs)
    )


def _close(bar: DailyBar) -> Shown:
    return Shown(label="Close", day=bar.day, value=bar.close, unit=Unit.RUPEES)


def _cross_check(
    cross: Cross | None,
    direction: Direction,
    evidence: Callable[[Relation], Evidence],
    above: bool,
) -> Check:
    """Trigger on a crossing in `direction`, re-arm on the opposite one, else quiet."""
    if cross is None:
        relation = Relation.ABOVE if above else Relation.BELOW
        return Check(SignalKind.QUIET, lambda: evidence(relation))
    relation = Relation.CROSSED_ABOVE if cross is Cross.UP else Relation.CROSSED_BELOW
    signal = SignalKind.TRIGGER if cross.value == direction.value else SignalKind.REARM
    return Check(signal, lambda: evidence(relation))


def _level_check(holds: bool, evidence: Callable[[], Evidence]) -> Check:
    return Check(SignalKind.TRIGGER if holds else SignalKind.REARM, evidence)


class PriceCross(Data):
    """The close crosses a price level. Re-arms when it crosses back."""

    kind: Literal[RuleCondition.PRICE_CROSS] = RuleCondition.PRICE_CROSS
    direction: Direction = Field(title="Direction")
    level: Annotated[Decimal, Field(gt=0, allow_inf_nan=False, title="Price level")]

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        closes = [bar.close for bar in bars]
        crosses = crossovers(closes, [self.level] * len(closes))

        def at(i: int) -> Check:
            bar = bars[i]

            def evidence(relation: Relation) -> Evidence:
                readings = [_close(bar)]
                if i > 0:
                    readings.append(
                        Shown(
                            label="Close, session before",
                            day=bars[i - 1].day,
                            value=bars[i - 1].close,
                            unit=Unit.RUPEES,
                        )
                    )
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula="The close crosses the level when it ends a session on the other "
                    "side of it from the last session that did not close exactly on it.",
                    readings=tuple(readings),
                    comparison=Comparison(
                        left=Figure(label="Close", value=bar.close, unit=Unit.RUPEES),
                        relation=relation,
                        right=Figure(label="your level", value=self.level, unit=Unit.RUPEES),
                    ),
                )

            if bar.close == self.level:
                return Check(SignalKind.QUIET, lambda: evidence(Relation.AT_OR_ABOVE))
            return _cross_check(crosses[i], self.direction, evidence, bar.close > self.level)

        return at


class Near52w(Data):
    """The close is within a band of the 52-week high or low: the highest high or lowest low of
    the latest 252 sessions, today's included. Quiet until 252 sessions are stored. Re-arms when
    the close moves outside the band.
    """

    kind: Literal[RuleCondition.NEAR_52W] = RuleCondition.NEAR_52W
    extreme: Extreme = Field(title="52-week high or low")
    within_percent: Percent = Field(title="Within, percent")

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        if self.extreme is Extreme.HIGH:
            extremes = rolling_high([bar.high for bar in bars], SESSIONS_IN_52_WEEKS)
        else:
            extremes = rolling_low([bar.low for bar in bars], SESSIONS_IN_52_WEEKS)
        label = f"52-week {self.extreme.value}"
        picked = "highest high" if self.extreme is Extreme.HIGH else "lowest low"

        def at(i: int) -> Check:
            bar, extreme = bars[i], extremes[i]
            if extreme.value is None:
                return Check(
                    SignalKind.QUIET, None, _too_few(f"The {label}", SESSIONS_IN_52_WEEKS, i + 1)
                )
            distance = (bar.close - extreme.value) / extreme.value * HUNDRED
            holds = abs(distance) <= self.within_percent

            def evidence() -> Evidence:
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula=f"(close - {label}) / {label} * 100, against your band. The "
                    f"{label} is the {picked} of the latest {SESSIONS_IN_52_WEEKS} sessions.",
                    readings=(
                        _close(bar),
                        _shown(label.capitalize(), bar, extreme, Unit.RUPEES),
                        Shown(
                            label=f"Close from the {label}",
                            day=bar.day,
                            value=distance,
                            unit=Unit.PERCENT,
                            inputs={"close": bar.close, "extreme": extreme.value},
                        ),
                    ),
                    comparison=Comparison(
                        left=Figure(
                            label=f"Close from the {label}", value=distance, unit=Unit.PERCENT
                        ),
                        relation=Relation.WITHIN if holds else Relation.OUTSIDE,
                        right=Figure(
                            label="your band", value=self.within_percent, unit=Unit.PERCENT
                        ),
                    ),
                )

            return _level_check(holds, evidence)

        return at


class Drawdown(Data):
    """The close is at least a threshold below its peak: the highest close of the latest
    `lookback_sessions`, today's included. Quiet until that many sessions are stored. Re-arms
    when the close recovers to less than the threshold below.
    """

    kind: Literal[RuleCondition.DRAWDOWN] = RuleCondition.DRAWDOWN
    threshold_percent: Percent = Field(title="Below the peak, percent")
    lookback_sessions: Annotated[int, Field(ge=2, le=2500)] = Field(
        default=SESSIONS_IN_52_WEEKS, title="Peak over the latest sessions"
    )

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        peaks = rolling_high([bar.close for bar in bars], self.lookback_sessions)

        def at(i: int) -> Check:
            bar, peak = bars[i], peaks[i]
            if peak.value is None:
                return Check(
                    SignalKind.QUIET, None, _too_few("The peak", self.lookback_sessions, i + 1)
                )
            drawdown = (bar.close - peak.value) / peak.value * HUNDRED
            holds = drawdown <= -self.threshold_percent

            def evidence() -> Evidence:
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula="(close - peak) / peak * 100, against your threshold. The peak is "
                    f"the highest close of the latest {self.lookback_sessions} sessions.",
                    readings=(
                        _close(bar),
                        _shown("Peak close", bar, peak, Unit.RUPEES),
                        Shown(
                            label="Close from the peak",
                            day=bar.day,
                            value=drawdown,
                            unit=Unit.PERCENT,
                            inputs={"close": bar.close, "peak": peak.value},
                        ),
                    ),
                    comparison=Comparison(
                        left=Figure(label="Close from the peak", value=drawdown, unit=Unit.PERCENT),
                        relation=Relation.AT_OR_BELOW if holds else Relation.ABOVE,
                        right=Figure(
                            label="your threshold",
                            value=-self.threshold_percent,
                            unit=Unit.PERCENT,
                        ),
                    ),
                )

            return _level_check(holds, evidence)

        return at


class EmaCross(Data):
    """EMA(fast) crosses EMA(slow) in a direction, on daily closes. Re-arms on the opposite
    cross.
    """

    kind: Literal[RuleCondition.EMA_CROSS] = RuleCondition.EMA_CROSS
    fast: Period = Field(title="Fast EMA period")
    slow: Period = Field(title="Slow EMA period")
    direction: Direction = Field(title="Direction")

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError(f"The fast period {self.fast} must be below the slow {self.slow}.")
        return self

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        closes = [bar.close for bar in bars]
        fast, slow = ema(closes, self.fast), ema(closes, self.slow)
        crosses = crossovers([r.value for r in fast], [r.value for r in slow])
        fast_label, slow_label = f"EMA({self.fast})", f"EMA({self.slow})"

        def at(i: int) -> Check:
            bar = bars[i]
            if fast[i].value is None or slow[i].value is None:
                return Check(SignalKind.QUIET, None, _too_few(slow_label, self.slow, i + 1))
            fast_value, slow_value = _known(fast[i]), _known(slow[i])

            def evidence(relation: Relation) -> Evidence:
                readings = [
                    _close(bar),
                    _shown(fast_label, bar, fast[i], Unit.RUPEES),
                    _shown(slow_label, bar, slow[i], Unit.RUPEES),
                ]
                if i > 0 and slow[i - 1].value is not None:
                    before = bars[i - 1]
                    readings += [
                        _shown(f"{fast_label}, session before", before, fast[i - 1], Unit.RUPEES),
                        _shown(f"{slow_label}, session before", before, slow[i - 1], Unit.RUPEES),
                    ]
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula="EMA = previous EMA + k * (close - previous EMA), k = 2 / (period + "
                    "1), seeded with the simple average of the first period closes. The fast "
                    "EMA crosses the slow when it ends a session on the other side of it.",
                    readings=tuple(readings),
                    comparison=Comparison(
                        left=Figure(label=fast_label, value=fast_value, unit=Unit.RUPEES),
                        relation=relation,
                        right=Figure(label=slow_label, value=slow_value, unit=Unit.RUPEES),
                    ),
                )

            return _cross_check(crosses[i], self.direction, evidence, fast_value > slow_value)

        return at


class RsiReentry(Data):
    """Wilder's RSI comes back across a level after at least `min_sessions` sessions in a row
    beyond it: strictly below it for oversold, strictly above for overbought. A session exactly
    on the level neither extends nor ends the stay. Re-arms on every session beyond the level.
    """

    kind: Literal[RuleCondition.RSI_REENTRY] = RuleCondition.RSI_REENTRY
    period: Period = Field(default=14, title="RSI period")
    zone: RsiZone = Field(title="Zone")
    level: Percent = Field(title="Level")
    min_sessions: Annotated[int, Field(ge=1, le=250)] = Field(title="Sessions beyond, at least")

    @model_validator(mode="after")
    def _level_on_its_side(self) -> Self:
        if self.zone is RsiZone.OVERSOLD and self.level >= 50:
            raise ValueError(f"An oversold level must be below 50, not {self.level}.")
        if self.zone is RsiZone.OVERBOUGHT and self.level <= 50:
            raise ValueError(f"An overbought level must be above 50, not {self.level}.")
        return self

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        readings = rsi([bar.close for bar in bars], self.period)
        oversold = self.zone is RsiZone.OVERSOLD

        def beyond(value: Decimal) -> bool:
            return value < self.level if oversold else value > self.level

        def back(value: Decimal) -> bool:
            return value > self.level if oversold else value < self.level

        # The run of sessions beyond the level that ends just before each session.
        stays: list[int] = []
        run = 0
        for reading in readings:
            stays.append(run)
            if reading.value is None:
                run = 0
            elif beyond(reading.value):
                run += 1
            elif back(reading.value):
                run = 0
        label = f"RSI({self.period})"
        side = "below" if oversold else "above"

        def at(i: int) -> Check:
            bar, reading = bars[i], readings[i]
            if reading.value is None:
                return Check(SignalKind.QUIET, None, _too_few(label, self.period + 1, i + 1))
            value = reading.value
            stay = stays[i]
            fired = back(value) and stay >= self.min_sessions

            def evidence() -> Evidence:
                shown = [_close(bar), _shown(label, bar, reading, Unit.NUMBER)]
                if i > 0 and readings[i - 1].value is not None:
                    shown.append(
                        _shown(
                            f"{label}, session before", bars[i - 1], readings[i - 1], Unit.NUMBER
                        )
                    )
                shown.append(
                    Shown(
                        label=f"Sessions in a row {side} {self.level:f} before this one",
                        day=bar.day,
                        value=Decimal(stay),
                        unit=Unit.SESSIONS,
                        inputs={"at_least": Decimal(self.min_sessions)},
                    )
                )
                if fired:
                    relation = Relation.CROSSED_ABOVE if oversold else Relation.CROSSED_BELOW
                elif value == self.level:
                    relation = Relation.AT_OR_ABOVE
                else:
                    relation = Relation.ABOVE if value > self.level else Relation.BELOW
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula=f"RSI = 100 * average gain / (average gain + average loss), Wilder "
                    f"averages over {self.period} sessions. Fires when RSI comes back "
                    f"{'above' if oversold else 'below'} the level after at least "
                    f"{self.min_sessions} sessions in a row {side} it.",
                    readings=tuple(shown),
                    comparison=Comparison(
                        left=Figure(label=label, value=value, unit=Unit.NUMBER),
                        relation=relation,
                        right=Figure(label="your level", value=self.level, unit=Unit.NUMBER),
                    ),
                )

            if fired:
                return Check(SignalKind.TRIGGER, evidence)
            if beyond(value):
                return Check(SignalKind.REARM, evidence)
            return Check(SignalKind.QUIET, evidence)

        return at


class MacdCross(Data):
    """The MACD line (EMA(fast) - EMA(slow) of closes) crosses its signal line (an EMA of the
    MACD line). Re-arms on the opposite cross.
    """

    kind: Literal[RuleCondition.MACD_CROSS] = RuleCondition.MACD_CROSS
    fast: Period = Field(default=12, title="Fast EMA period")
    slow: Period = Field(default=26, title="Slow EMA period")
    signal: Period = Field(default=9, title="Signal EMA period")
    direction: Direction = Field(title="Direction")

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError(f"The fast period {self.fast} must be below the slow {self.slow}.")
        return self

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        readings = macd([bar.close for bar in bars], self.fast, self.slow, self.signal)
        lines = [r.line for r in readings]
        signals = [r.signal for r in readings]
        crosses = crossovers([r.value for r in lines], [r.value for r in signals])

        def at(i: int) -> Check:
            bar = bars[i]
            if lines[i].value is None or signals[i].value is None:
                return Check(
                    SignalKind.QUIET,
                    None,
                    _too_few("The MACD signal line", self.slow + self.signal - 1, i + 1),
                )
            line, signal = _known(lines[i]), _known(signals[i])

            def evidence(relation: Relation) -> Evidence:
                shown = [
                    _close(bar),
                    _shown("MACD line", bar, lines[i], Unit.NUMBER),
                    _shown("Signal line", bar, signals[i], Unit.NUMBER),
                ]
                if i > 0 and signals[i - 1].value is not None:
                    before = bars[i - 1]
                    shown += [
                        _shown("MACD line, session before", before, lines[i - 1], Unit.NUMBER),
                        _shown("Signal line, session before", before, signals[i - 1], Unit.NUMBER),
                    ]
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula=f"MACD line = EMA({self.fast}) - EMA({self.slow}) of closes; signal "
                    f"line = EMA({self.signal}) of the MACD line. Fires when the MACD line ends "
                    "a session on the other side of the signal line.",
                    readings=tuple(shown),
                    comparison=Comparison(
                        left=Figure(label="MACD line", value=line, unit=Unit.NUMBER),
                        relation=relation,
                        right=Figure(label="signal line", value=signal, unit=Unit.NUMBER),
                    ),
                )

            return _cross_check(crosses[i], self.direction, evidence, line > signal)

        return at


class VolumeSpike(Data):
    """The session's volume is at least a multiple of the average of the `window` sessions
    before it. Re-arms when a session's volume is below the multiple.
    """

    kind: Literal[RuleCondition.VOLUME_SPIKE] = RuleCondition.VOLUME_SPIKE
    window: Annotated[int, Field(ge=2, le=250)] = Field(default=20, title="Average over sessions")
    multiple: Annotated[Decimal, Field(gt=1, le=100, allow_inf_nan=False)] = Field(
        title="At least this many times the average"
    )

    def checks(self, bars: Sequence[DailyBar]) -> Checks:
        ratios = volume_spike([Decimal(bar.volume) for bar in bars], self.window)

        def at(i: int) -> Check:
            bar, ratio = bars[i], ratios[i]
            if ratio.value is None:
                reason = (
                    f"The average volume of the {self.window} sessions before is zero."
                    if i >= self.window
                    else _too_few("The average volume", self.window + 1, i + 1)
                )
                return Check(SignalKind.QUIET, None, reason)
            value = ratio.value
            holds = value >= self.multiple

            def evidence() -> Evidence:
                return Evidence(
                    day=bar.day,
                    close=bar.close,
                    formula=f"Volume / the average volume of the {self.window} sessions before "
                    "it, against your multiple.",
                    readings=(
                        _close(bar),
                        Shown(
                            label="Volume", day=bar.day, value=Decimal(bar.volume), unit=Unit.SHARES
                        ),
                        _shown("Volume against its average", bar, ratio, Unit.MULTIPLE),
                    ),
                    comparison=Comparison(
                        left=Figure(
                            label="Volume against its average", value=value, unit=Unit.MULTIPLE
                        ),
                        relation=Relation.AT_OR_ABOVE if holds else Relation.BELOW,
                        right=Figure(
                            label="your multiple", value=self.multiple, unit=Unit.MULTIPLE
                        ),
                    ),
                )

            return _level_check(holds, evidence)

        return at


Condition = Annotated[
    PriceCross | Near52w | Drawdown | EmaCross | RsiReentry | MacdCross | VolumeSpike,
    Field(discriminator="kind"),
]
CONDITION: TypeAdapter[Condition] = TypeAdapter(Condition)
CONDITION_TYPES: tuple[type[Data], ...] = (
    PriceCross,
    Near52w,
    Drawdown,
    EmaCross,
    RsiReentry,
    MacdCross,
    VolumeSpike,
)


def parse(kind: RuleCondition, parameters: dict[str, Any]) -> Condition:
    """A stored or sent condition, validated."""
    return CONDITION.validate_python({**parameters, "kind": kind})


def parameters(condition: Condition) -> dict[str, Any]:
    """What `alert_rule.parameters` stores: every parameter, defaults included, as JSON."""
    return condition.model_dump(mode="json", exclude={"kind"})


@fixed_context
def checks(condition: Condition, bars: Sequence[DailyBar]) -> Checks:
    """The condition over `bars`, oldest first, answering for any session by position. Both
    the series and each answer are worked out in the maths package's fixed decimal context.
    """
    return fixed_context(condition.checks(bars))
