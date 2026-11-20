"""Starting research on a company, moving it between states and writing its thesis.

Each write runs in the caller's transaction, is audited with before and after, and writes
nothing when the values are the ones already stored.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.models import AuditLog, Candidate, Instrument, InstrumentSector, ResearchRun, Thesis
from alphapulse.models.enums import CandidateState
from alphapulse.models.research import REJECT_REASON_LENGTH, THESIS_FIELD_LENGTH
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.watchlist import entries as watchlist

State = CandidateState

# Every move a stored candidate can make. Starting research is the only way in.
MOVES: Mapping[State, frozenset[State]] = {
    State.RESEARCHING: frozenset({State.CANDIDATE, State.REJECTED}),
    State.CANDIDATE: frozenset({State.WATCHLIST, State.RESEARCHING, State.REJECTED}),
    State.WATCHLIST: frozenset({State.CANDIDATE, State.REJECTED}),
    State.REJECTED: frozenset({State.RESEARCHING}),
}
# A candidate or watchlist name keeps these thesis fields filled.
_DECIDED = frozenset({State.CANDIDATE, State.WATCHLIST})


class InvalidDecisionError(ValueError):
    """The request itself is wrong, whatever the company's state."""


class DecisionRefusedError(ValueError):
    """The company's state does not allow the change."""


@dataclass(frozen=True)
class ThesisText:
    """The thesis template of plan L6, each field trimmed and None when empty."""

    why_company: str | None = None
    why_now: str | None = None
    must_go_right: str | None = None
    proves_wrong: str | None = None
    exit_triggers: str | None = None

    @classmethod
    def parse(cls, raw: Mapping[str, str | None]) -> "ThesisText":
        values: dict[str, str | None] = {}
        for field in fields(cls):
            text = (raw.get(field.name) or "").strip()
            if len(text) > THESIS_FIELD_LENGTH:
                raise InvalidDecisionError(
                    f"{THESIS_NAMES[field.name].capitalize()} is {len(text):,} characters. "
                    f"Keep each field to {THESIS_FIELD_LENGTH:,}."
                )
            values[field.name] = text or None
        return cls(**values)

    @classmethod
    def stored(cls, row: Thesis | None) -> "ThesisText":
        if row is None:
            return cls()
        return cls(**{field.name: getattr(row, field.name) for field in fields(cls)})

    def missing_for_candidate(self) -> list[str]:
        return [THESIS_NAMES[name] for name in NEEDED_FOR_CANDIDATE if getattr(self, name) is None]

    def as_json(self) -> dict[str, str | None]:
        return {field.name: getattr(self, field.name) for field in fields(self)}


THESIS_NAMES: Mapping[str, str] = {
    "why_company": "why this company",
    "why_now": "why now",
    "must_go_right": "what must go right",
    "proves_wrong": "what would prove the thesis wrong",
    "exit_triggers": "the exit triggers",
}
NEEDED_FOR_CANDIDATE = ("why_company", "why_now", "proves_wrong")


def _words(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _label(instrument: Instrument) -> str:
    return instrument.symbol or instrument.name


def _audit(
    session: Session,
    instrument: Instrument,
    action: str,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any],
    now: datetime,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="candidate",
            entity_id=instrument.isin,
            before=None if before is None else dict(before),
            after=dict(after),
        )
    )


def _state_json(row: Candidate) -> dict[str, str | None]:
    return {"state": row.state.value, "reject_reason": row.reject_reason}


def _stored(session: Session, instrument: Instrument) -> Candidate:
    row = session.get(Candidate, instrument.id)
    if row is None:
        raise DecisionRefusedError(
            f"{_label(instrument)} is not being researched. Start research on it first."
        )
    return row


def newest_run_id(session: Session) -> int | None:
    return session.scalar(
        select(ResearchRun.id).order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc()).limit(1)
    )


def start_research(
    session: Session, instrument: Instrument, run_id: int | None, *, now: datetime
) -> bool:
    """Start research on a company in the Nifty 500 list, from `run_id` or else the newest
    run. Starting one already being researched changes nothing. Returns whether anything
    changed.
    """
    row = session.get(Candidate, instrument.id)
    if row is not None:
        if row.state == State.RESEARCHING:
            return False
        raise DecisionRefusedError(
            f"{_label(instrument)} is already on the board as {row.state.value}."
            + (" Reopen it to research it again." if row.state == State.REJECTED else "")
        )
    if session.get(InstrumentSector, instrument.id) is None:
        raise InvalidDecisionError(
            f"{_label(instrument)} is not in the Nifty 500 list, so it has no sector to "
            "research it in."
        )
    if run_id is None:
        run_id = newest_run_id(session)
    elif session.get(ResearchRun, run_id) is None:
        raise RunNotFoundError(f"no research run {run_id}")
    row = Candidate(
        instrument_id=instrument.id,
        state=State.RESEARCHING,
        run_id=run_id,
        started_at=now,
        changed_at=now,
    )
    session.add(row)
    _audit(session, instrument, "start_research", None, {**_state_json(row), "run_id": run_id}, now)
    session.flush()
    return True


def _reason(text: str | None) -> str:
    reason = (text or "").strip()
    if not reason or len(reason) > REJECT_REASON_LENGTH:
        raise InvalidDecisionError(
            f"Give a reason of 1 to {REJECT_REASON_LENGTH} characters for rejecting it."
        )
    return reason


def move(
    session: Session,
    instrument: Instrument,
    target: State,
    reason: str | None,
    *,
    now: datetime,
) -> bool:
    """Move a company being researched to `target`. Rejecting needs a reason, which is read
    only then; moving to candidate needs the thesis fields in `NEEDED_FOR_CANDIDATE`. The same
    state and reason again change nothing. Moving to watchlist puts it on the watchlist, up to
    its cap, and moving out takes it off. Returns whether anything changed.
    """
    row = _stored(session, instrument)
    reject_reason = _reason(reason) if target == State.REJECTED else None
    if (row.state, row.reject_reason) == (target, reject_reason):
        return False
    if target != row.state and target not in MOVES[row.state]:
        allowed = sorted(MOVES[row.state], key=list(State).index)
        raise DecisionRefusedError(
            f"{_label(instrument)} cannot move from {row.state.value} to "
            f"{target.value}. From {row.state.value} it can move to "
            f"{_words([state.value for state in allowed])}."
        )
    if target == State.CANDIDATE:
        missing = ThesisText.stored(session.get(Thesis, instrument.id)).missing_for_candidate()
        if missing:
            raise DecisionRefusedError(
                f"Write {_words(missing)} in the thesis before making {_label(instrument)} a "
                "candidate."
            )
    try:
        if target == State.WATCHLIST:
            watchlist.join_from_candidate(session, instrument, now=now)
        elif row.state == State.WATCHLIST:
            watchlist.leave_from_candidate(session, instrument, now=now)
    except watchlist.WatchlistRefusedError as error:
        raise DecisionRefusedError(str(error)) from None
    before = _state_json(row)
    row.state, row.reject_reason, row.changed_at = target, reject_reason, now
    _audit(session, instrument, "set_candidate_state", before, _state_json(row), now)
    session.flush()
    return True


def write_thesis(
    session: Session, instrument: Instrument, text: ThesisText, *, now: datetime
) -> bool:
    """Replace the thesis of a company being researched. A candidate or watchlist name keeps
    the fields it needed. The same text again changes nothing. Returns whether anything
    changed.
    """
    row = _stored(session, instrument)
    stored = session.get(Thesis, instrument.id)
    before = ThesisText.stored(stored)
    if text == before:
        return False
    missing = text.missing_for_candidate()
    if row.state in _DECIDED and missing:
        raise DecisionRefusedError(
            f"{_label(instrument)} is {row.state.value}, so its thesis keeps why this "
            f"company, why now and what would prove the thesis wrong. Missing: {_words(missing)}."
        )
    _audit(
        session,
        instrument,
        "set_thesis",
        None if stored is None else before.as_json(),
        text.as_json(),
        now,
    )
    if stored is None:
        session.add(Thesis(instrument_id=instrument.id, updated_at=now, **text.as_json()))
    else:
        for name, value in text.as_json().items():
            setattr(stored, name, value)
        stored.updated_at = now
    row.changed_at = now
    session.flush()
    return True
