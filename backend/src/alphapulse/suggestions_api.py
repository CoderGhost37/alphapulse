"""What the Alerts inbox and the Today screen read, and Kushagra's moves on a suggestion:
snooze, dismiss, mark that he acted on it himself, or confirm the split or bonus it found
pending.
"""

import logging
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import case, func, select

from alphapulse.alerts.detail import ALERT, Alert, AlertType
from alphapulse.alerts.prefs import change_channel_prefs, channel_prefs
from alphapulse.http_body import problems
from alphapulse.ledger import actions, transactions
from alphapulse.ledger_api import guard
from alphapulse.models import AlertEvent, Instrument, Notification, Suggestion
from alphapulse.models.enums import (
    NotificationChannel,
    NotificationStatus,
    Provider,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.picks.message import MESSAGE, PicksMessage
from alphapulse.rules_api import RuleEventOut, event_out
from alphapulse.suggestions import store
from alphapulse.suggestions.health import HEALTH, ActionPending, InputDue, JobFailed, LoginExpiring
from alphapulse.suggestions.store import (
    InvalidMoveError,
    MoveRefusedError,
    SuggestionNotFoundError,
    shown,
    shown_state,
)
from alphapulse.system_api import Db, IstDatetime, Now

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/suggestions", tags=["suggestions"])

# The inbox's order: what needs Kushagra first.
STATE_ORDER = [
    SuggestionState.OPEN,
    SuggestionState.SNOOZED,
    SuggestionState.ACTED,
    SuggestionState.DISMISSED,
]
# Longer than a note may be, so a refusal can say how long it was.
NoteText = Annotated[str, StringConstraints(max_length=20_000)]


class JobFailedOut(BaseModel):
    reason: Literal["job_failed"]
    job: str
    run_id: int
    error: str
    failed_at: IstDatetime


class LoginExpiringOut(BaseModel):
    reason: Literal["login_expiring"]
    provider: Provider
    expires_at: IstDatetime
    days_left: int = Field(description="IST calendar days left when the reminder was built.")
    checked_at: IstDatetime = Field(description="The token check the reminder read.")


class InputDueOut(BaseModel):
    reason: Literal["input_due"]
    input: str = Field(description="Which manual input: amc_portfolios, nifty_pe and so on.")
    period: str = Field(description="The occasion it is due for, such as a month.")
    items: list[str] = Field(description="What is missing, or where to get it.")


class NotificationOut(BaseModel):
    channel: NotificationChannel
    status: NotificationStatus
    attempted_at: IstDatetime
    delivered_at: IstDatetime | None
    detail: str | None


class InboxSuggestionOut(BaseModel):
    id: int
    kind: SuggestionKind
    state: SuggestionState = Field(description="A snooze that has run out shows as open.")
    snoozed_until: IstDatetime | None
    headline: str
    action: str = Field(description="What to consider doing, in words. Never an order.")
    created_at: IstDatetime
    state_changed_at: IstDatetime
    note: str | None = Field(description="What was done to resolve the suggestion.")
    event: RuleEventOut | None = Field(
        description="For a rule suggestion: the event, the rule as it was and every input."
    )
    health: (
        Annotated[
            JobFailedOut | LoginExpiringOut | InputDueOut | ActionPending,
            Field(discriminator="reason"),
        ]
        | None
    ) = Field(description="For a data-health suggestion: what was found.")
    picks: PicksMessage | None = Field(
        default=None,
        description="For a fund picks suggestion: the monthly digest with its orders as it was "
        "built, or a price alert for one stock on his buy list.",
    )
    alert: Alert | None = Field(
        default=None,
        description="For an alert: what it found, with its figures as they were when built. "
        "Null when this version cannot read them.",
    )
    notifications: list[NotificationOut]


OUTS: dict[type, type[JobFailedOut | LoginExpiringOut | InputDueOut | ActionPending]] = {
    JobFailed: JobFailedOut,
    LoginExpiring: LoginExpiringOut,
    InputDue: InputDueOut,
    ActionPending: ActionPending,
}


class SuggestionCountsOut(BaseModel):
    open: int
    snoozed: int
    acted: int
    dismissed: int


class SuggestionsOut(BaseModel):
    as_of: IstDatetime
    counts: SuggestionCountsOut = Field(
        description="How many are in each state as shown, for the kind asked or every kind."
    )
    suggestions: list[InboxSuggestionOut]


class SnoozeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    until: AwareDatetime = Field(description="When it shows as open again. Must be in the future.")


class ActIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: NoteText | None = Field(default=None, description="What you did, up to 1,000 characters.")


def _outs(db: Db, rows: list[Suggestion], now: datetime) -> list[InboxSuggestionOut]:
    ids = [row.id for row in rows]
    sent: dict[int, list[NotificationOut]] = {}
    for notification in db.scalars(
        select(Notification)
        .where(Notification.suggestion_id.in_(ids))
        .order_by(Notification.attempted_at, Notification.id)
    ):
        sent.setdefault(notification.suggestion_id, []).append(
            NotificationOut.model_validate(notification, from_attributes=True)
        )
    event_ids = [row.alert_event_id for row in rows if row.alert_event_id is not None]
    events = {
        event.id: event_out(event, instrument)
        for event, instrument in db.execute(
            select(AlertEvent, Instrument)
            .join(Instrument, Instrument.id == AlertEvent.instrument_id)
            .where(AlertEvent.id.in_(event_ids))
        ).all()
    }
    found = []
    for row in rows:
        state = shown(row, now)
        health = None
        picks = None
        alert = None
        try:
            if row.kind is SuggestionKind.FUND_PICKS:
                picks = MESSAGE.validate_python(row.detail)
            elif row.kind is SuggestionKind.ALERT:
                alert = ALERT.validate_python(row.detail)
            elif row.detail is not None:
                detail = HEALTH.validate_python(row.detail)
                out = OUTS[type(detail)]
                health = out.model_validate(detail.model_dump())
        except ValidationError:
            # Such as one a later version wrote. Its headline and action still show, and the
            # rest of the inbox with it. The error would quote his figures, so only the id is
            # logged.
            log.warning("a suggestion's detail cannot be read", extra={"suggestion_id": row.id})
        found.append(
            InboxSuggestionOut(
                id=row.id,
                kind=row.kind,
                state=state,
                snoozed_until=row.snoozed_until if state is SuggestionState.SNOOZED else None,
                headline=row.headline,
                action=row.action,
                created_at=row.created_at,
                state_changed_at=row.state_changed_at,
                note=row.note,
                event=None if row.alert_event_id is None else events[row.alert_event_id],
                health=health,
                picks=picks,
                alert=alert,
                notifications=sent.get(row.id, []),
            )
        )
    return found


@router.get("")
def list_suggestions(
    db: Db,
    now: Now,
    state: Annotated[SuggestionState | None, Query(description="As shown.")] = None,
    kind: SuggestionKind | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> SuggestionsOut:
    """Suggestions open first, then snoozed, acted and dismissed, each newest first, with the
    counts by state.
    """
    showing = shown_state(now)
    counted = select(showing, func.count()).group_by(showing)
    query = select(Suggestion)
    if kind is not None:
        counted = counted.where(Suggestion.kind == kind)
        query = query.where(Suggestion.kind == kind)
    if state is not None:
        query = query.where(showing == state.value)
    counts = {SuggestionState(value): number for value, number in db.execute(counted).all()}
    rank = case({s.value: i for i, s in enumerate(STATE_ORDER)}, value=showing)
    rows = list(
        db.scalars(
            query.order_by(rank, Suggestion.created_at.desc(), Suggestion.id.desc()).limit(limit)
        )
    )
    return SuggestionsOut(
        as_of=now,
        counts=SuggestionCountsOut(**{s.value: counts.get(s, 0) for s in SuggestionState}),
        suggestions=_outs(db, rows, now),
    )


def _answer(db: Db, suggestion: Suggestion, now: datetime) -> InboxSuggestionOut:
    db.commit()
    return _outs(db, [suggestion], now)[0]


REFUSALS: dict[type[Exception], int] = {
    SuggestionNotFoundError: status.HTTP_404_NOT_FOUND,
    MoveRefusedError: status.HTTP_409_CONFLICT,
    InvalidMoveError: status.HTTP_422_UNPROCESSABLE_CONTENT,
}
Refusals = (SuggestionNotFoundError, MoveRefusedError, InvalidMoveError)


def _refused(error: Exception) -> HTTPException:
    return HTTPException(REFUSALS[type(error)], str(error))


@router.post("/{suggestion_id}/snooze", responses=problems(404, 409, 422))
def snooze_suggestion(suggestion_id: int, body: SnoozeIn, db: Db, now: Now) -> InboxSuggestionOut:
    """Hide an open or snoozed suggestion until a time in the future, audited as
    `suggestion_snooze`.
    """
    try:
        suggestion = store.snooze(db, suggestion_id, body.until, now=now)
    except Refusals as error:
        raise _refused(error) from None
    return _answer(db, suggestion, now)


@router.post("/{suggestion_id}/dismiss", responses=problems(404, 409))
def dismiss_suggestion(suggestion_id: int, db: Db, now: Now) -> InboxSuggestionOut:
    """Dismiss an open or snoozed suggestion, audited as `suggestion_dismiss`."""
    try:
        suggestion = store.dismiss(db, suggestion_id, now=now)
    except Refusals as error:
        raise _refused(error) from None
    return _answer(db, suggestion, now)


@router.post("/{suggestion_id}/act", responses=problems(404, 409, 422))
def act_on_suggestion(suggestion_id: int, body: ActIn, db: Db, now: Now) -> InboxSuggestionOut:
    """Mark that you acted on an open or snoozed suggestion yourself, with an optional note,
    audited as `suggestion_act`. AlphaPulse places no orders.
    """
    try:
        suggestion = store.act(db, suggestion_id, body.note, now=now)
    except Refusals as error:
        raise _refused(error) from None
    return _answer(db, suggestion, now)


@router.post("/{suggestion_id}/confirm-action", responses=problems(404, 409, 422))
def confirm_action(suggestion_id: int, db: Db, now: Now) -> InboxSuggestionOut:
    """Confirm the split or bonus a live `action_pending` suggestion found, on the terms it
    stored, and mark the suggestion acted. Every account's lots of the share are rebuilt as
    `POST /api/corporate-actions` rebuilds them, audited as `corporate_action_add` and
    `suggestion_act`. Refused unless the action is still pending now, on the same terms, and
    the sources agree on them.
    """
    try:
        terms = store.pending_action(db, suggestion_id)
        # Before the action is added, which would otherwise mark it acted by the system.
        suggestion = store.act(
            db,
            suggestion_id,
            f"Confirmed the {terms.ratio_from}:{terms.ratio_to} {terms.type.value}.",
            now=now,
        )
    except Refusals as error:
        raise _refused(error) from None
    guard(
        lambda: actions.confirm_pending(
            db,
            transactions.resolve_instrument(db, terms.isin),
            terms.type,
            terms.ex_date,
            terms.ratio_from,
            terms.ratio_to,
            now=now,
        )
    )
    return _answer(db, suggestion, now)


class AlertChannelsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert: AlertType
    telegram: bool
    grok_bot: bool


class AlertChannelsChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert: AlertType
    telegram: bool | None = Field(default=None, description="Null leaves it as it is.")
    grok_bot: bool | None = Field(default=None, description="Null leaves it as it is.")


class AlertChannelsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channels: list[AlertChannelsChange] = Field(
        description="The channels to turn on or off. A type or channel left out is unchanged."
    )


def _channels_out(db: Db) -> list[AlertChannelsOut]:
    prefs = channel_prefs(db)
    return [
        AlertChannelsOut(
            alert=t,
            telegram=NotificationChannel.TELEGRAM in prefs[t],
            grok_bot=NotificationChannel.GROK_BOT in prefs[t],
        )
        for t in AlertType
    ]


@router.get("/alert-channels")
def get_alert_channels(db: Db) -> list[AlertChannelsOut]:
    """Which channels each alert type goes out on besides the Alerts inbox, which takes every
    alert. A type never set goes on every channel.
    """
    return _channels_out(db)


@router.put("/alert-channels")
def put_alert_channels(body: AlertChannelsIn, db: Db, now: Now) -> list[AlertChannelsOut]:
    """Turn channels on or off per alert type, audited as `set_alert_channels`. Only what is
    named changes, so a page opened before another change does not undo it.
    """
    changes: dict[AlertType, dict[NotificationChannel, bool]] = {}
    for row in body.channels:
        named = {
            NotificationChannel.TELEGRAM: row.telegram,
            NotificationChannel.GROK_BOT: row.grok_bot,
        }
        changes.setdefault(row.alert, {}).update({c: v for c, v in named.items() if v is not None})
    change_channel_prefs(db, changes, now=now)
    db.commit()
    return _channels_out(db)
