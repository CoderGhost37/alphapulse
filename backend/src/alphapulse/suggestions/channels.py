"""Sending a suggestion on every channel, with one `notification` row per channel that says
whether it arrived.

The in-app inbox reads the suggestion's own row, so writing it delivers it. Telegram gets a
short copy of every open suggestion from the last day that `wants_telegram` picks and it has not
yet taken, a failed one included, so a message Telegram refused goes again on the job's next
run. The plan's Grok Bot webhook is not built; when it is, Telegram keeps what Grok Bot does not
accept.
"""

import logging
from datetime import datetime, timedelta
from typing import assert_never

import httpx2
from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from alphapulse import telegram
from alphapulse.clock import IST
from alphapulse.models import Notification, Suggestion
from alphapulse.models.enums import (
    NotificationChannel,
    NotificationStatus,
    SuggestionKind,
    SuggestionState,
)
from alphapulse.picks import message
from alphapulse.picks.digest import PicksDigest
from alphapulse.settings import Settings
from alphapulse.suggestions.health import HEALTH, ActionPending, InputDue, JobFailed, LoginExpiring
from alphapulse.suggestions.inputs import ManualInput
from alphapulse.telegram import TelegramError

log = logging.getLogger(__name__)

# How long after it was built a suggestion is still sent. Older ones stay in the inbox only, so
# turning Telegram on does not replay the past.
TELEGRAM_WINDOW = timedelta(hours=24)
# Telegram asks a bot for about one message a second to one chat. A larger evening goes out
# over the job's next runs.
TELEGRAM_BATCH = 10
# A price alert says "Now". One that Telegram did not take within this long stays in the inbox
# only, so a retry never reports a price that has moved on.
PRICE_ALERT_WINDOW = timedelta(minutes=10)
WHERE = "Open Alerts in AlphaPulse for the detail."


def _record(
    session: Session,
    suggestion: Suggestion,
    channel: NotificationChannel,
    now: datetime,
    failure: str | None = None,
) -> None:
    """Writes the channel's row for the suggestion, over the row of an earlier attempt."""
    row = session.scalar(
        select(Notification).where(
            Notification.suggestion_id == suggestion.id, Notification.channel == channel
        )
    )
    if row is None:
        row = Notification(suggestion_id=suggestion.id, channel=channel)
        session.add(row)
    row.status = NotificationStatus.DELIVERED if failure is None else NotificationStatus.FAILED
    row.attempted_at = now
    row.delivered_at = now if failure is None else None
    row.detail = failure


def notify(session: Session, suggestion: Suggestion, now: datetime) -> None:
    """Delivers a new suggestion in the app."""
    _record(session, suggestion, NotificationChannel.IN_APP, now)


def wants_telegram(suggestion: Suggestion) -> bool:
    """The whole Telegram policy. Everything is in the inbox; this picks what also reaches his
    phone: the fund picks, his own rules' alerts, the Upstox login running out, the AMC files
    only he can fetch, and failures of the jobs the picks depend on.
    """
    match suggestion.kind:
        case SuggestionKind.FUND_PICKS | SuggestionKind.RULE:
            return True
        case SuggestionKind.DATA_HEALTH:
            try:
                health = HEALTH.validate_python(suggestion.detail)
            except ValidationError:
                # A detail this code cannot read is sent rather than lost.
                return True
            match health:
                case LoginExpiring():
                    return True
                case JobFailed(blocks_picks=blocks):
                    return blocks
                case InputDue(input=name):
                    return name == ManualInput.AMC_PORTFOLIOS.value
                case ActionPending():
                    return False
                case other:
                    assert_never(other)
        case other:
            assert_never(other)


def telegram_text(suggestion: Suggestion) -> str:
    """The suggestion in plain words: its headline, when a login expires, and what to consider.
    Never an order, and no figure of an event. A fund picks message names share counts and
    prices for him to place the order himself.
    """
    if suggestion.kind is SuggestionKind.FUND_PICKS and suggestion.detail is not None:
        try:
            picks = message.MESSAGE.validate_python(suggestion.detail)
        except ValidationError:
            picks = None
        if isinstance(picks, PicksDigest | message.PicksGoodPrice):
            return message.telegram_text(picks, suggestion.headline, suggestion.action)
    lines = [suggestion.headline]
    try:
        health = None if suggestion.detail is None else HEALTH.validate_python(suggestion.detail)
    except ValidationError:
        # A detail this code cannot read still has its headline and action to send.
        health = None
    if isinstance(health, LoginExpiring):
        expires = health.expires_at.astimezone(IST)
        lines.append(f"It expires on {expires.day} {expires:%b %Y} at {expires:%H:%M} IST.")
    tail = [", ".join(health.items)] if isinstance(health, InputDue) and health.items else []
    return "\n\n".join([*lines, suggestion.action, *tail, WHERE])


def _pending(session: Session, now: datetime) -> list[Suggestion]:
    # Open suggestions of the last day are few, so the policy runs here rather than in SQL.
    found = session.scalars(
        select(Suggestion)
        .outerjoin(
            Notification,
            and_(
                Notification.suggestion_id == Suggestion.id,
                Notification.channel == NotificationChannel.TELEGRAM,
            ),
        )
        .where(
            Suggestion.state == SuggestionState.OPEN,
            Suggestion.created_at > now - TELEGRAM_WINDOW,
            or_(Notification.id.is_(None), Notification.status == NotificationStatus.FAILED),
        )
        .order_by(Suggestion.id)
    )
    return [
        suggestion
        for suggestion in found
        if wants_telegram(suggestion) and not _expired(suggestion, now)
    ][:TELEGRAM_BATCH]


def _expired(suggestion: Suggestion, now: datetime) -> bool:
    if suggestion.kind is not SuggestionKind.FUND_PICKS:
        return False
    try:
        found = message.MESSAGE.validate_python(suggestion.detail)
    except ValidationError:
        return False
    return (
        isinstance(found, message.PicksGoodPrice | message.PicksBackInRange)
        and suggestion.created_at <= now - PRICE_ALERT_WINDOW
    )


def _claim(session: Session, suggestion: Suggestion) -> bool:
    """Locks the suggestion until its attempt is committed, and says whether it still needs
    sending. Two jobs deliver, so one sending at the same moment skips it, or finds it sent once
    the lock is free.
    """
    locked = session.scalar(
        select(Suggestion.id)
        .where(Suggestion.id == suggestion.id)
        .with_for_update(skip_locked=True)
    )
    if locked is None:
        return False
    sent = session.scalar(
        select(Notification.id).where(
            Notification.suggestion_id == suggestion.id,
            Notification.channel == NotificationChannel.TELEGRAM,
            Notification.status == NotificationStatus.DELIVERED,
        )
    )
    return sent is None


def deliver(
    session: Session,
    settings: Settings,
    now: datetime,
    *,
    transport: httpx2.BaseTransport | None = None,
) -> int:
    """Copies each pending suggestion to Telegram and commits each attempt as it is recorded,
    so a run that fails later does not send a message twice. Skips one another process is
    sending. Stops at the first one Telegram does not take and leaves the rest for the next run.
    Returns the suggestions it tried.
    """
    unusable: str | None = None
    try:
        bot = telegram.read_bot(settings)
    except TelegramError as error:
        bot, unusable = None, str(error)
    if bot is None and unusable is None:
        return 0
    pending = _pending(session, now)
    if not pending:
        return 0
    if bot is None:
        # Said on one suggestion, where the inbox shows it, rather than on every one.
        _record(session, pending[0], NotificationChannel.TELEGRAM, now, unusable)
        session.commit()
        log.warning("Telegram is not set up", extra={"reason": unusable})
        return 1
    tried = 0
    with telegram.open_telegram(bot, transport) as chat:
        for suggestion in pending:
            if not _claim(session, suggestion):
                continue
            tried += 1
            try:
                chat.send(telegram_text(suggestion))
            except TelegramError as error:
                _record(session, suggestion, NotificationChannel.TELEGRAM, now, str(error))
                session.commit()
                log.warning(
                    "Telegram did not take a suggestion",
                    extra={"suggestion_id": suggestion.id, "reason": str(error)},
                )
                break
            _record(session, suggestion, NotificationChannel.TELEGRAM, now)
            session.commit()
    return tried
