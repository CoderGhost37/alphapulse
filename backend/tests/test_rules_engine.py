"""The rule conditions and the firing machine, over synthetic daily bars: each fires exactly once
per crossing, holds while a level condition holds, re-arms, and stays silent through a cooldown.
"""

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal, localcontext
from itertools import pairwise

import pytest
from pydantic import ValidationError

from alphapulse.maths import CONTEXT
from alphapulse.models.enums import RuleCondition, RulePhase
from alphapulse.rules.conditions import (
    Condition,
    Direction,
    Drawdown,
    EmaCross,
    Extreme,
    MacdCross,
    Near52w,
    PriceCross,
    RsiReentry,
    RsiZone,
    SignalKind,
    VolumeSpike,
    checks,
    parameters,
    parse,
)
from alphapulse.rules.engine import Replay, replay
from alphapulse.rules.evidence import Relation, Unit
from alphapulse.stored_bars import DailyBar

D = Decimal
FIRST = date(2024, 1, 1)


def series(closes: Sequence[Decimal], volumes: Sequence[int] | None = None) -> list[DailyBar]:
    return [
        DailyBar(
            FIRST + timedelta(days=i),
            close,
            close + 1,
            close - 1,
            close,
            1000 if volumes is None else volumes[i],
        )
        for i, close in enumerate(closes)
    ]


def triangle(sessions: int, period: int = 60, low: int = 100, height: int = 30) -> list[Decimal]:
    """A wave that rises for half the period and falls for the other half, with a slow drift so
    no two sessions are equal."""
    half = period // 2
    closes = []
    for i in range(sessions):
        phase = i % period
        rise = phase if phase < half else period - phase
        closes.append(D(low) + D(height) * D(rise) / D(half) + D(i) / D(1000))
    return closes


def reference_ema(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """EMA written out from its definition, independent of the maths package."""
    with localcontext(CONTEXT):
        found: list[Decimal | None] = [None] * (period - 1)
        value = sum(values[:period], D(0)) / period
        found.append(value)
        k = D(2) / (period + 1)
        for close in values[period:]:
            value = value + k * (close - value)
            found.append(value)
        return found


def sign_changes(a: Sequence[Decimal | None], b: Sequence[Decimal | None], up: bool) -> list[int]:
    """Sessions where a - b turns positive (or negative) from its last non-zero sign."""
    found, last = [], 0
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        if x is None or y is None or x == y:
            continue
        sign = 1 if x > y else -1
        if last and sign != last and (sign > 0) == up:
            found.append(i)
        last = sign
    return found


def fired(
    condition: Condition, bars: Sequence[DailyBar], cooldown: int = 0, start: int = 0
) -> Replay:
    return replay(checks(condition, bars), start, len(bars), cooldown)


@pytest.mark.parametrize("direction", list(Direction))
def test_an_ema_cross_fires_exactly_once_per_crossing_of_the_reference_series(
    direction: Direction,
) -> None:
    bars = series(triangle(400))
    closes = [bar.close for bar in bars]
    fast, slow = reference_ema(closes, 9), reference_ema(closes, 21)
    expected = sign_changes(fast, slow, up=direction is Direction.UP)
    assert len(expected) >= 5

    result = fired(EmaCross(fast=9, slow=21, direction=direction), bars)

    assert [fire.index for fire in result.fires] == expected
    for fire in result.fires:
        assert fire.check.evidence is not None
        evidence = fire.check.evidence()
        relation = Relation.CROSSED_ABOVE if direction is Direction.UP else Relation.CROSSED_BELOW
        assert evidence.comparison.relation is relation
        assert evidence.comparison.left.value == fast[fire.index]
        assert evidence.comparison.right.value == slow[fire.index]
        shown = {reading.label: reading for reading in evidence.readings}
        assert shown["EMA(9), session before"].value == fast[fire.index - 1]
        assert shown["EMA(21)"].inputs["previous_ema"] == slow[fire.index - 1]
        assert evidence.day == bars[fire.index].day


def test_a_macd_cross_and_a_price_cross_fire_once_per_crossing() -> None:
    bars = series(triangle(400))
    closes = [bar.close for bar in bars]
    line = [
        None if f is None or s is None else f - s
        for f, s in zip(reference_ema(closes, 12), reference_ema(closes, 26), strict=True)
    ]
    defined = [value for value in line if value is not None]
    signal: list[Decimal | None] = [None] * (len(line) - len(defined))
    signal += reference_ema(defined, 9)
    macd_result = fired(MacdCross(direction=Direction.DOWN), bars)
    assert [f.index for f in macd_result.fires] == sign_changes(line, signal, up=False)

    level = D(115)
    price_result = fired(PriceCross(direction=Direction.UP, level=level), bars)
    expected = sign_changes(closes, [level] * len(closes), up=True)
    assert [f.index for f in price_result.fires] == expected
    # One rise through the level in each of the 7 waves.
    assert len(expected) == 7


def test_a_level_condition_fires_on_entry_holds_and_fires_again_after_clearing() -> None:
    # Falls 30% from 130 to 91 over sessions 20-35, recovers, then falls again.
    closes = [D(130)] * 20 + [D(130 - 2.6 * i).quantize(D("0.01")) for i in range(1, 16)]
    closes += [D(125)] * 10 + [D(100)] * 5
    bars = series(closes)
    result = fired(Drawdown(threshold_percent=D(20), lookback_sessions=20), bars)

    first_below = next(i for i, c in enumerate(closes) if c <= D(104))
    assert [f.index for f in result.fires] == [first_below, 45]
    assert result.phase is RulePhase.FIRED
    assert result.fired_index == 45
    evidence = result.fires[0].check.evidence
    assert evidence is not None
    comparison = evidence().comparison
    assert comparison.relation is Relation.AT_OR_BELOW
    assert comparison.right.value == D(-20)
    assert comparison.left.unit is Unit.PERCENT


def test_a_cooldown_suppresses_a_second_fire_until_it_has_passed() -> None:
    bars = series(triangle(400))
    condition = PriceCross(direction=Direction.UP, level=D(115))
    every = [f.index for f in fired(condition, bars).fires]
    gaps = [b - a for a, b in pairwise(every)]
    assert set(gaps) == {60}

    cooled = fired(condition, bars, cooldown=60)
    assert [f.index for f in cooled.fires] == every[::2]
    assert cooled.suppressed == len(every) // 2

    just_past = fired(condition, bars, cooldown=59)
    assert [f.index for f in just_past.fires] == every


def test_the_machine_starts_armed_at_the_start_session_and_reports_its_phase() -> None:
    bars = series(triangle(400))
    condition = PriceCross(direction=Direction.UP, level=D(115))
    every = [f.index for f in fired(condition, bars).fires]
    later = fired(condition, bars, start=every[2] + 1)
    assert [f.index for f in later.fires] == every[3:]

    nothing = replay(checks(condition, bars), len(bars), len(bars), 0)
    assert nothing.fires == []
    assert nothing.phase is RulePhase.ARMED
    with pytest.raises(ValueError, match="cooldown"):
        replay(checks(condition, bars), 0, 1, -1)


def test_rsi_fires_only_after_a_long_enough_stay_beyond_the_level() -> None:
    # RSI(5) is below 30 for 8 sessions in the slide, then for 2 in the later dip.
    closes = [D(100) + D(i % 2) for i in range(20)]
    closes += [D(100) - D(3) * k for k in range(1, 9)]
    closes += [D(80) + D(4) * k for k in range(1, 8)]
    closes += [D(100), D(90), D(80), D(72), D(95), D(105), D(110)]
    bars = series(closes)
    long_stay = fired(
        RsiReentry(zone=RsiZone.OVERSOLD, level=D(30), min_sessions=5, period=5), bars
    )
    short_stay = fired(
        RsiReentry(zone=RsiZone.OVERSOLD, level=D(30), min_sessions=2, period=5), bars
    )
    assert [f.index for f in long_stay.fires] == [28]
    assert [f.index for f in short_stay.fires] == [28, 39]
    evidence = long_stay.fires[0].check.evidence
    assert evidence is not None
    shown = evidence()
    assert shown.comparison.relation is Relation.CROSSED_ABOVE
    stay = next(r for r in shown.readings if r.unit is Unit.SESSIONS)
    assert stay.value >= 5


def test_near_52w_and_volume_spike_are_quiet_with_a_reason_until_warmed_up() -> None:
    bars = series([D(100) + D(i) / 10 for i in range(300)], volumes=[1000] * 299 + [5000])
    near = checks(Near52w(extreme=Extreme.HIGH, within_percent=D(2)), bars)
    assert near(250).signal is SignalKind.QUIET
    assert near(250).reason == "The 52-week high needs 252 sessions; 251 are stored."
    assert near(251).signal is SignalKind.TRIGGER

    spike = checks(VolumeSpike(multiple=D(3)), bars)
    assert spike(5).reason == "The average volume needs 21 sessions; 6 are stored."
    assert spike(298).signal is SignalKind.REARM
    last = spike(299)
    assert last.signal is SignalKind.TRIGGER
    assert last.evidence is not None
    assert last.evidence().comparison.left.value == D(5)


def test_parameters_round_trip_and_bad_ones_are_refused() -> None:
    condition = EmaCross(fast=50, slow=200, direction=Direction.UP)
    stored = parameters(condition)
    assert stored == {"fast": 50, "slow": 200, "direction": "up"}
    assert parse(RuleCondition.EMA_CROSS, stored) == condition
    assert parameters(MacdCross(direction=Direction.UP)) == {
        "fast": 12,
        "slow": 26,
        "signal": 9,
        "direction": "up",
    }
    with pytest.raises(ValidationError, match="must be below the slow"):
        EmaCross(fast=21, slow=9, direction=Direction.UP)
    with pytest.raises(ValidationError, match="oversold level must be below 50"):
        RsiReentry(zone=RsiZone.OVERSOLD, level=D(70), min_sessions=3)
    with pytest.raises(ValidationError):
        parse(RuleCondition.DRAWDOWN, {"threshold_percent": "120"})
