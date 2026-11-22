"""add telegram channel

Revision ID: 0046
Revises: 0045
Create Date: 2026-11-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CHANNELS = ("in_app",)
NEW_CHANNELS = ("in_app", "telegram")


def _channels(old: Sequence[str], new: Sequence[str]) -> None:
    """The column holds the longest value, so it is resized before its CHECK names it.
    Autogenerate does not see a changed CHECK on an existing table, so it is swapped by hand.
    """
    name = op.f("ck_notification_notificationchannel")
    op.drop_constraint(name, "notification", type_="check")
    op.alter_column(
        "notification",
        "channel",
        type_=sa.String(max(len(value) for value in new)),
        existing_type=sa.String(max(len(value) for value in old)),
        existing_nullable=False,
    )
    quoted = ", ".join(f"'{value}'" for value in new)
    op.create_check_constraint(name, "notification", f"channel IN ({quoted})")


def upgrade() -> None:
    _channels(OLD_CHANNELS, NEW_CHANNELS)


def downgrade() -> None:
    op.execute("DELETE FROM notification WHERE channel = 'telegram'")
    _channels(NEW_CHANNELS, OLD_CHANNELS)
