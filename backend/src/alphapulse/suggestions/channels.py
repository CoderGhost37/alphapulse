"""Sending a suggestion on every channel, with one `notification` row per channel that says
whether it arrived.

The in-app inbox reads the suggestion's own row, so writing it delivers it. Telegram gets a
short copy of every open suggestion from the last day that `wants_telegram` picks and it has not
yet taken, a failed one included, so a message Telegram refused goes again on the job's next
run. Grok Bot gets each alert (`alphapulse.alerts`) as signed JSON: a stop met or a big move as
soon as it is built, the others together in one digest from `DIGEST_AT` IST. Kushagra chooses
per alert type which of the two take it (`alerts.prefs`). A delivery is recorded once per
suggestion and channel, so a retry never sends one that arrived.
"""

import hashlib
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, time, timedelta
from typing import Any, assert_never

import httpx2
from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from alphapulse import grok, telegram
from alphapulse.alerts import words
from alphapulse.alerts.detail import ALERT, URGENT, Alert, AlertType, BigMove, alert_type
from alphapulse.alerts.prefs import Prefs, channel_prefs
from alphapulse.clock import IST, Clock, utc_now
from alphapulse.grok import GrokError, Post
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
WHERE = "Open Alerts in AlphaPulse for the detail."
# How long after it was due an alert is still sent to Grok Bot.
GROK_WINDOW = timedelta(hours=24)
GROK_BATCH = 10
# What the inbox says of an alert whose channel he turned off between two tries of it.
TURNED_OFF = "Turned off for this alert before Grok Bot took it"
NEVER = datetime.min.replace(tzinfo=UTC)
# Half an hour after the close, when no order of the day can go in any more.
DIGEST_AT = time(16, 0)
SCHEMA = "alphapulse.alerts/1"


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


def _alert(suggestion: Suggestion) -> Alert | None:
    if suggestion.kind is not SuggestionKind.ALERT or suggestion.detail is None:
        return None
    try:
        return ALERT.validate_python(suggestion.detail)
    except ValidationError:
        return None


def _chosen(suggestion: Suggestion, prefs: Prefs, channel: NotificationChannel) -> bool:
    """Whether he left the channel on for the alert's type, read from the stored type alone, so
    an alert whose figures this code cannot read still goes. One of no known type does not:
    nothing says he wants it there.
    """
    # Whatever JSON the row holds, one odd row must not stop the rest from going out.
    detail: object = suggestion.detail
    named = detail.get("alert") if isinstance(detail, dict) else None
    found = next((t for t in AlertType if t.value == named), None)
    return found is not None and channel in prefs[found]


def wants_telegram(suggestion: Suggestion, prefs: Prefs) -> bool:
    """The whole Telegram policy. Everything is in the inbox; this picks what also reaches his
    phone: the fund picks digest, his own rules' alerts, the Upstox login running out, the AMC files
    only he can fetch, failures of the jobs the picks depend on, and each alert type he left on
    for Telegram.
    """
    match suggestion.kind:
        case SuggestionKind.ALERT:
            return _chosen(suggestion, prefs, NotificationChannel.TELEGRAM)
        case SuggestionKind.FUND_PICKS:
            try:
                picks = message.MESSAGE.validate_python(suggestion.detail)
            except ValidationError:
                return True
            # A price alert stored before 25 Nov 2026 said "Now" about a price long gone.
            return isinstance(picks, PicksDigest)
        case SuggestionKind.RULE:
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
    alert = _alert(suggestion)
    if alert is not None:
        return "\n\n".join([suggestion.headline, words.figures(alert), suggestion.action, WHERE])
    if suggestion.kind is SuggestionKind.FUND_PICKS and suggestion.detail is not None:
        try:
            picks = message.MESSAGE.validate_python(suggestion.detail)
        except ValidationError:
            picks = None
        if isinstance(picks, PicksDigest):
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


def _unsent(
    session: Session, now: datetime, channel: NotificationChannel, window: timedelta
) -> list[Suggestion]:
    """Open suggestions of the last `window` the channel has not taken, a failed one included."""
    return list(
        session.scalars(
            select(Suggestion)
            .outerjoin(
                Notification,
                and_(
                    Notification.suggestion_id == Suggestion.id,
                    Notification.channel == channel,
                ),
            )
            .where(
                Suggestion.state == SuggestionState.OPEN,
                Suggestion.created_at > now - window,
                or_(Notification.id.is_(None), Notification.status == NotificationStatus.FAILED),
            )
            .order_by(Suggestion.id)
        )
    )


def _pending(session: Session, now: datetime, prefs: Prefs) -> list[Suggestion]:
    # Open suggestions of the last day are few, so the policy runs here rather than in SQL.
    found = _unsent(session, now, NotificationChannel.TELEGRAM, TELEGRAM_WINDOW)
    return [s for s in found if wants_telegram(s, prefs)][:TELEGRAM_BATCH]


def _wanted(session: Session, suggestion: Suggestion, channel: NotificationChannel) -> bool:
    """Whether he wants the suggestion on `channel`, by his choices as they are now."""
    prefs = channel_prefs(session, fresh=True)
    if channel is NotificationChannel.TELEGRAM:
        return wants_telegram(suggestion, prefs)
    return _chosen(suggestion, prefs, channel)


def _claim(
    session: Session, suggestion: Suggestion, channel: NotificationChannel, *, wait: bool = False
) -> bool:
    """Locks the suggestion until its attempt is committed, and says whether it still needs
    sending on `channel`. Two jobs deliver, so one sending at the same moment skips it, or
    finds it sent once the lock is free. With `wait` it waits for the lock instead. A run can
    take minutes, so whether it is still open and still wanted there is read again now.
    """
    locked = session.scalar(
        select(Suggestion)
        .where(Suggestion.id == suggestion.id, Suggestion.state == SuggestionState.OPEN)
        .with_for_update(skip_locked=not wait)
        .execution_options(populate_existing=True)
    )
    if locked is None:
        return False
    if not _wanted(session, locked, channel):
        return False
    sent = session.scalar(
        select(Notification.id).where(
            Notification.suggestion_id == suggestion.id,
            Notification.channel == channel,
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
    pending = _pending(session, now, channel_prefs(session))
    if not pending:
        return 0
    if bot is None:
        # Said on one suggestion, where the inbox shows it, rather than on every one.
        if not _claim(session, pending[0], NotificationChannel.TELEGRAM):
            return 0
        _record(session, pending[0], NotificationChannel.TELEGRAM, now, unusable)
        session.commit()
        log.warning("Telegram is not set up", extra={"reason": unusable})
        return 1
    tried = 0
    with telegram.open_telegram(bot, transport) as chat:
        for suggestion in pending:
            if not _claim(session, suggestion, NotificationChannel.TELEGRAM):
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


def _link(settings: Settings, alert: Alert) -> str:
    """The screen the alert is about: Alerts for a big move, Today for the rest."""
    path = "/alerts" if isinstance(alert, BigMove) else "/"
    base = settings.app_url
    return path if base is None else base.rstrip("/") + path


def _numbers(alert: Alert) -> dict[str, str]:
    """Every figure of the alert as a string, so no money passes through a float."""
    skip = {"alert", "isin", "symbol", "name"}
    found = {}
    for name, value in ALERT.dump_python(alert, mode="json").items():
        if name in skip or value is None:
            continue
        found[name] = str(value).lower() if isinstance(value, bool) else str(value)
    return found


def grok_item(settings: Settings, suggestion: Suggestion, alert: Alert) -> dict[str, Any]:
    return {
        "suggestion_id": suggestion.id,
        "alert_type": alert.alert,
        "symbol": alert.symbol,
        "name": alert.name,
        "isin": alert.isin,
        "headline": suggestion.headline,
        "action": suggestion.action,
        "numbers": _numbers(alert),
        "created_at": suggestion.created_at.astimezone(IST).isoformat(),
        "link": _link(settings, alert),
    }


def grok_payload(
    settings: Settings,
    delivery: str,
    kind: str,
    items: Sequence[tuple[Suggestion, Alert]],
    now: datetime,
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "delivery_id": delivery,
        "delivery": kind,
        "sent_at": now.astimezone(IST).isoformat(),
        "alerts": [grok_item(settings, s, a) for s, a in items],
    }


def _digest_id(now: datetime, ids: Sequence[int]) -> str:
    joined = ",".join(str(i) for i in sorted(ids)).encode()
    day = now.astimezone(IST).date().isoformat()
    return f"digest-{day}-{hashlib.sha256(joined).hexdigest()[:16]}"


def _digest_due(created_at: datetime) -> datetime:
    """`DIGEST_AT` on the alert's own IST day, or at once for one built after it."""
    at = datetime.combine(created_at.astimezone(IST).date(), DIGEST_AT, IST)
    return max(at, created_at)


def _grok_pending(
    session: Session, now: datetime, prefs: Prefs
) -> tuple[list[tuple[Suggestion, Alert]], list[tuple[Suggestion, Alert]]]:
    """The alerts Grok Bot has not taken that he left on for it: urgent ones, and the rest
    once their digest is due, each for `GROK_WINDOW` from then. Urgent ones never tried go
    first, then the longest untried, so ones that keep failing cannot hold back a new one.
    """
    urgent: list[tuple[Suggestion, Alert]] = []
    digest: list[tuple[Suggestion, Alert]] = []
    # A digest alert is due up to a day after it was built, so two windows reach every one.
    for suggestion in _unsent(session, now, NotificationChannel.GROK_BOT, 2 * GROK_WINDOW):
        alert = _alert(suggestion)
        if alert is None or NotificationChannel.GROK_BOT not in prefs[alert_type(alert)]:
            continue
        soon = alert_type(alert) in URGENT
        due = suggestion.created_at if soon else _digest_due(suggestion.created_at)
        if due <= now < due + GROK_WINDOW:
            (urgent if soon else digest).append((suggestion, alert))
    tried = {
        suggestion_id: attempted_at
        for suggestion_id, attempted_at in session.execute(
            select(Notification.suggestion_id, Notification.attempted_at).where(
                Notification.channel == NotificationChannel.GROK_BOT,
                Notification.suggestion_id.in_([s.id for s, _ in urgent]),
            )
        )
    }
    urgent.sort(key=lambda item: tried.get(item[0].id, NEVER))
    return urgent[:GROK_BATCH], digest


def deliver_grok(
    session: Session,
    settings: Settings,
    now: datetime,
    *,
    transport: httpx2.BaseTransport | None = None,
    clock: Clock = utc_now,
    sleep: Callable[[float], None] | None = None,
    digests: bool = True,
) -> int:
    """Sends Grok Bot each urgent alert on its own and, from `DIGEST_AT` IST, the rest in one
    digest, committing each attempt as it is recorded so a later failure sends nothing twice.
    Goes on past a body the routine refused, and stops at any other failure, which the rest
    would meet too, leaving them for the next run. His choices are read again before every try,
    so an alert he turned off during a pause is not sent. Only the `suggestions` job sends
    digests, so two jobs never share one out. Returns the alerts it tried.
    """
    unusable: str | None = None
    try:
        webhook = grok.read_webhook(settings)
    except GrokError as error:
        webhook, unusable = None, str(error)
    if webhook is None and unusable is None:
        return 0
    urgent, digest = _grok_pending(session, now, channel_prefs(session))
    if not digests:
        digest = []
    if not urgent and not digest:
        return 0
    if webhook is None:
        first = (urgent or digest)[0][0]
        if not _claim(session, first, NotificationChannel.GROK_BOT):
            return 0
        _record(session, first, NotificationChannel.GROK_BOT, now, unusable)
        session.commit()
        log.warning("Grok Bot is not set up", extra={"reason": unusable})
        return 1
    batches = [("urgent", [item]) for item in urgent]
    if digest:
        batches.append(("digest", digest))
    tried = 0
    with grok.open_grok(webhook, clock, transport, sleep) as bot:
        for kind, items in batches:
            # The other job may hold one of a digest's alerts to send it on Telegram. Waiting
            # for it keeps the digest whole, and that job never waits for a lock in turn.
            claimed = [
                (s, a)
                for s, a in items
                if _claim(session, s, NotificationChannel.GROK_BOT, wait=kind == "digest")
            ]
            if not claimed:
                continue
            tried += len(claimed)
            delivery = ""

            def post(
                kind: str = kind, claimed: list[tuple[Suggestion, Alert]] = claimed
            ) -> Post | None:
                nonlocal delivery
                for item in list(claimed):
                    if not _wanted(session, item[0], NotificationChannel.GROK_BOT):
                        claimed.remove(item)
                        _record(session, item[0], NotificationChannel.GROK_BOT, now, TURNED_OFF)
                if not claimed:
                    return None
                ids = [s.id for s, _ in claimed]
                delivery = f"alert-{ids[0]}" if kind == "urgent" else _digest_id(now, ids)
                return Post(grok_payload(settings, delivery, kind, claimed, now), delivery)

            try:
                bot.send(post)
            except GrokError as error:
                for suggestion, _ in claimed:
                    _record(session, suggestion, NotificationChannel.GROK_BOT, now, str(error))
                session.commit()
                log.warning(
                    "Grok Bot did not take a delivery",
                    extra={
                        "delivery_id": delivery,
                        "suggestion_ids": [s.id for s, _ in claimed],
                        "reason": str(error),
                    },
                )
                if error.refused:
                    continue
                break
            for suggestion, _ in claimed:
                _record(session, suggestion, NotificationChannel.GROK_BOT, now)
            session.commit()
    return tried
