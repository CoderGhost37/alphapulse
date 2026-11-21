"""The pure firing state machine: a condition's answers per session in, fires out. No clock, no
database.

A rule stands armed, fired or cooling down for each name (plan, Rules and suggestions):

- armed: a trigger fires and the rule is fired; anything else leaves it armed.
- fired: a trigger leaves it fired (the condition still holds); a re-arm makes it armed once
  cooled, else cooling down; quiet leaves it fired.
- cooling down: a trigger fires once cooled, else it is suppressed and the rule is fired again;
  anything else makes it armed once cooled.

Cooled means more than `cooldown` sessions have passed since the session it last fired on, so
with cooldown N the rule is silent for the N sessions after a fire. A trigger inside the cooldown
is counted as suppressed and needs a fresh re-arm, so one long condition never fires twice.
Sessions are stored bars, so a session with no bar does not count.

The machine is replayed from the first session the rule may fire on every time, so the same
bars always give the same fires; `evaluate` stores only the fires on sessions it has not
evaluated before.
"""

from dataclasses import dataclass, field

from alphapulse.models.enums import RulePhase
from alphapulse.rules.conditions import Check, Checks, SignalKind


@dataclass(frozen=True, slots=True)
class Fire:
    index: int
    check: Check


@dataclass(slots=True)
class Replay:
    phase: RulePhase = RulePhase.ARMED
    fired_index: int | None = None
    suppressed: int = 0
    fires: list[Fire] = field(default_factory=list)


def replay(checks: Checks, start: int, end: int, cooldown: int) -> Replay:
    """Run the machine over sessions `start` to `end - 1`, starting armed."""
    if cooldown < 0:
        raise ValueError(f"cooldown must not be negative, got {cooldown}")
    state = Replay()
    for i in range(start, end):
        check = checks(i)
        cooled = state.fired_index is None or i - state.fired_index > cooldown
        if check.signal is SignalKind.TRIGGER:
            if state.phase is RulePhase.ARMED or (state.phase is RulePhase.COOLING_DOWN and cooled):
                state.phase, state.fired_index = RulePhase.FIRED, i
                state.fires.append(Fire(i, check))
            elif state.phase is RulePhase.COOLING_DOWN:
                state.phase = RulePhase.FIRED
                state.suppressed += 1
        elif state.phase is RulePhase.FIRED and check.signal is SignalKind.REARM:
            state.phase = RulePhase.ARMED if cooled else RulePhase.COOLING_DOWN
        elif state.phase is RulePhase.COOLING_DOWN and cooled:
            state.phase = RulePhase.ARMED
    return state
