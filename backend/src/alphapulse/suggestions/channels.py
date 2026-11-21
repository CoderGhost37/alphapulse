"""Sending a new suggestion on every channel, with a `notification` row for each attempt.

Only the in-app inbox exists. The plan's Grok Bot webhook and Telegram bot join `CHANNELS` when
they are built, each answering whether it delivered.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from alphapulse.models import Notification, Suggestion
from alphapulse.models.enums import NotificationChannel, NotificationStatus


@dataclass(frozen=True, slots=True)
class Delivery:
    delivered: bool
    # Why it was not delivered, redacted.
    detail: str | None = None


Send = Callable[[Suggestion], Delivery]


def _in_app(suggestion: Suggestion) -> Delivery:
    """The inbox reads the suggestion's own row, so writing it delivers it."""
    return Delivery(delivered=True)


CHANNELS: Mapping[NotificationChannel, Send] = {NotificationChannel.IN_APP: _in_app}


def notify(session: Session, suggestion: Suggestion, now: datetime) -> None:
    for channel, send in CHANNELS.items():
        delivery = send(suggestion)
        session.add(
            Notification(
                suggestion_id=suggestion.id,
                channel=channel,
                status=NotificationStatus.DELIVERED
                if delivery.delivered
                else NotificationStatus.FAILED,
                attempted_at=now,
                delivered_at=now if delivery.delivered else None,
                detail=delivery.detail,
            )
        )
