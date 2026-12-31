"""Which channels each alert type goes out on, besides the in-app inbox, which takes every one.
Kushagra sets them in Settings; until he does, every alert goes on every channel set up.
"""

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.alerts.detail import AlertType
from alphapulse.models import AuditLog, UserSettings
from alphapulse.models.enums import NotificationChannel

SETTINGS_KEY = "alert_channels"
# The inbox is where an alert is written, so it cannot be turned off.
CHOOSABLE = (NotificationChannel.TELEGRAM, NotificationChannel.GROK_BOT)
_LOCK_KEY = int.from_bytes(
    hashlib.blake2b(b"alphapulse.alert_channels", digest_size=8).digest(), "big", signed=True
)

Prefs = Mapping[AlertType, frozenset[NotificationChannel]]
DEFAULT: Prefs = {t: frozenset(CHOOSABLE) for t in AlertType}


def _json(prefs: Prefs) -> dict[str, Any]:
    return {t.value: {c.value: c in prefs[t] for c in CHOOSABLE} for t in AlertType}


def channel_prefs(session: Session, *, fresh: bool = False) -> Prefs:
    """The channels Kushagra chose per alert type. A type or channel he has not set is on.
    `fresh` reads the row again although the session already holds it.
    """
    found = session.get(UserSettings, SETTINGS_KEY, populate_existing=fresh)
    stored: dict[str, Any] = {} if found is None else found.value
    return {
        t: frozenset(c for c in CHOOSABLE if stored.get(t.value, {}).get(c.value, True) is True)
        for t in AlertType
    }


def change_channel_prefs(
    session: Session,
    changes: Mapping[AlertType, Mapping[NotificationChannel, bool]],
    *,
    now: datetime,
) -> None:
    """Turn only the named channels on or off, in the caller's transaction, over the choices as
    they are now. Two changes at once each keep the other's.
    """
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
    prefs = dict(channel_prefs(session, fresh=True))
    for alert, channels in changes.items():
        on = {c for c in CHOOSABLE if channels.get(c, c in prefs[alert])}
        prefs[alert] = frozenset(on)
    set_channel_prefs(session, prefs, now=now)


def set_channel_prefs(session: Session, prefs: Prefs, *, now: datetime) -> None:
    """Replace the choices in the caller's transaction, audited. The same choices again change
    nothing.
    """
    before = channel_prefs(session)
    if dict(before) == dict(prefs):
        return
    value = _json(prefs)
    statement = insert(UserSettings).values(key=SETTINGS_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_alert_channels",
            entity_type="user_settings",
            entity_id=SETTINGS_KEY,
            before=_json(before),
            after=value,
        )
    )
