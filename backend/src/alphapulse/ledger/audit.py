from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from alphapulse.models import AuditLog


def audit(
    session: Session,
    *,
    action: str,
    entity_type: str,
    entity_id: int,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
    now: datetime,
    actor: str = "user",
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=None if before is None else dict(before),
            after=None if after is None else dict(after),
        )
    )
