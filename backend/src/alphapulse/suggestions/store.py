"""Kushagra's moves on a suggestion: snooze it, dismiss it, or mark that he acted on it himself.
Each runs in the caller's transaction and is audited with before and after.

Only a live suggestion, open or snoozed, can move. A snooze that has run out shows as open, so
the inbox never needs a job to wake it.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, and_, case, or_, select
from sqlalchemy.orm import Session

from alphapulse.models import AuditLog, Suggestion
from alphapulse.models.enums import CorporateActionType, SuggestionKind, SuggestionState
from alphapulse.models.rules import SUGGESTION_NOTE_LENGTH
from alphapulse.suggestions.health import HEALTH, ActionPending

LIVE = (SuggestionState.OPEN, SuggestionState.SNOOZED)
ACTION_PREFIX = "action_pending:"


class SuggestionNotFoundError(LookupError):
    pass


class MoveRefusedError(ValueError):
    """The suggestion is not live, so it cannot move."""


class InvalidMoveError(ValueError):
    """The move as sent cannot be made."""


class Move(StrEnum):
    SNOOZE = "snooze"
    DISMISS = "dismiss"
    ACT = "act"


TARGETS = {
    Move.SNOOZE: SuggestionState.SNOOZED,
    Move.DISMISS: SuggestionState.DISMISSED,
    Move.ACT: SuggestionState.ACTED,
}
VERBS = {Move.SNOOZE: "snoozed", Move.DISMISS: "dismissed", Move.ACT: "marked acted"}


def shown_state(now: datetime) -> ColumnElement[Any]:
    """The state as the inbox shows it at `now`."""
    return case(
        (
            and_(Suggestion.state == SuggestionState.SNOOZED, Suggestion.snoozed_until <= now),
            SuggestionState.OPEN.value,
        ),
        else_=Suggestion.state,
    )


def shown(suggestion: Suggestion, now: datetime) -> SuggestionState:
    until = suggestion.snoozed_until
    if suggestion.state is SuggestionState.SNOOZED and until is not None and until <= now:
        return SuggestionState.OPEN
    return suggestion.state


def _snapshot(suggestion: Suggestion) -> dict[str, Any]:
    until = suggestion.snoozed_until
    return {
        "state": suggestion.state.value,
        "snoozed_until": None if until is None else until.isoformat(),
        "note": suggestion.note,
    }


def _live(session: Session, suggestion_id: int, verb: str) -> Suggestion:
    suggestion = session.get(Suggestion, suggestion_id, with_for_update=True)
    if suggestion is None:
        raise SuggestionNotFoundError(f"No suggestion has the id {suggestion_id}.")
    if suggestion.state not in LIVE:
        raise MoveRefusedError(
            f"This suggestion was {suggestion.state.value}, so it cannot be {verb}."
        )
    return suggestion


def _move(
    session: Session,
    suggestion_id: int,
    move: Move,
    now: datetime,
    *,
    until: datetime | None = None,
    note: str | None = None,
    actor: str = "user",
) -> Suggestion:
    suggestion = _live(session, suggestion_id, VERBS[move])
    before = _snapshot(suggestion)
    suggestion.state = TARGETS[move]
    suggestion.state_changed_at = now
    suggestion.snoozed_until = until
    suggestion.note = note
    session.add(
        AuditLog(
            occurred_at=now,
            actor=actor,
            action=f"suggestion_{move.value}",
            entity_type="suggestion",
            entity_id=str(suggestion.id),
            before=before,
            after=_snapshot(suggestion),
        )
    )
    session.flush()
    return suggestion


def action_key(instrument_id: int, kind: CorporateActionType, ex_date: date) -> str:
    return f"{ACTION_PREFIX}{instrument_id}:{kind.value}:{ex_date.isoformat()}"


def action_reminders(
    session: Session, instrument_id: int, kind: CorporateActionType, ex_date: date
) -> list[Suggestion]:
    """Every reminder of one pending split or bonus, oldest first: `action_key`, then the key
    with `:2`, `:3` and on for each time it came back after the system closed the one before.
    """
    key = action_key(instrument_id, kind, ex_date)
    return list(
        session.scalars(
            select(Suggestion)
            .where(
                or_(Suggestion.key == key, Suggestion.key.startswith(f"{key}:", autoescape=True))
            )
            .order_by(Suggestion.id)
        )
    )


def closed_by_system(session: Session, suggestion: Suggestion) -> bool:
    """Whether the system, not Kushagra, made the suggestion's latest move."""
    actor = session.scalar(
        select(AuditLog.actor)
        .where(AuditLog.entity_type == "suggestion", AuditLog.entity_id == str(suggestion.id))
        .order_by(AuditLog.id.desc())
        .limit(1)
    )
    return actor == "system"


def resolve(session: Session, key: str, note: str, now: datetime) -> None:
    suggestion_id = session.scalar(
        select(Suggestion.id)
        .where(Suggestion.key == key, Suggestion.state.in_(LIVE))
        .with_for_update()
    )
    if suggestion_id is not None:
        _move(session, suggestion_id, Move.ACT, now, note=note, actor="system")


def pending_action(session: Session, suggestion_id: int) -> ActionPending:
    """The terms of the split or bonus a live suggestion says is pending, as it stored them,
    for Kushagra to confirm. Refused when the sources disagree on them.
    """
    suggestion = _live(session, suggestion_id, "confirmed")
    detail = None
    if suggestion.kind is SuggestionKind.DATA_HEALTH and suggestion.detail is not None:
        detail = HEALTH.validate_python(suggestion.detail)
    if not isinstance(detail, ActionPending):
        raise InvalidMoveError("Only a pending split or bonus can be confirmed.")
    if detail.dispute is not None:
        raise MoveRefusedError(
            f"The sources disagree on this {detail.type.value}: {detail.dispute}. Its terms "
            "cannot be confirmed from the inbox."
        )
    return detail


def snooze(session: Session, suggestion_id: int, until: datetime, *, now: datetime) -> Suggestion:
    if until <= now:
        raise InvalidMoveError("Snooze it until a time in the future.")
    return _move(session, suggestion_id, Move.SNOOZE, now, until=until)


def dismiss(session: Session, suggestion_id: int, *, now: datetime) -> Suggestion:
    return _move(session, suggestion_id, Move.DISMISS, now)


def act(session: Session, suggestion_id: int, note: str | None, *, now: datetime) -> Suggestion:
    """Record that Kushagra acted on it himself, with what he did if he says."""
    text = None if note is None else note.strip() or None
    if text is not None and len(text) > SUGGESTION_NOTE_LENGTH:
        raise InvalidMoveError(
            f"The note is {len(text):,} characters. Keep it to {SUGGESTION_NOTE_LENGTH:,}."
        )
    return _move(session, suggestion_id, Move.ACT, now, note=text)
