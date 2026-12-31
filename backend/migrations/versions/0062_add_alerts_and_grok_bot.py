"""add alerts and the grok bot channel

Revision ID: 0062
Revises: 0061
Create Date: 2026-12-31
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0062"
down_revision: str | None = "0061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("rule", "data_health", "fund_picks")
NEW_KINDS = (*OLD_KINDS, "alert")
OLD_CHANNELS = ("in_app", "telegram")
NEW_CHANNELS = (*OLD_CHANNELS, "grok_bot")


def _check(table: str, column: str, name: str, values: Sequence[str]) -> None:
    """Autogenerate does not see a changed CHECK on an existing table, so it is swapped by
    hand. No new value is longer than the column's longest, so neither column is resized.
    """
    constraint = op.f(name)
    op.drop_constraint(constraint, table, type_="check")
    quoted = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(constraint, table, f"{column} IN ({quoted})")


def upgrade() -> None:
    _check("suggestion", "kind", "ck_suggestion_suggestionkind", NEW_KINDS)
    _check("notification", "channel", "ck_notification_notificationchannel", NEW_CHANNELS)


def downgrade() -> None:
    op.execute("DELETE FROM notification WHERE channel = 'grok_bot'")
    op.execute("DELETE FROM suggestion WHERE kind = 'alert'")
    _check("notification", "channel", "ck_notification_notificationchannel", OLD_CHANNELS)
    _check("suggestion", "kind", "ck_suggestion_suggestionkind", OLD_KINDS)
