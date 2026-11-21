"""add suggestion and notification

Revision ID: 0045
Revises: 0044
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "suggestion",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "rule",
                "data_health",
                name="suggestionkind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("alert_event_id", sa.Integer(), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("headline", sa.String(length=500), nullable=False),
        sa.Column("action", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "open",
                "snoozed",
                "dismissed",
                "acted",
                name="suggestionstate",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("state_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.CheckConstraint(
            "(kind = 'data_health') = (detail IS NOT NULL)",
            name=op.f("ck_suggestion_health_has_detail"),
        ),
        sa.CheckConstraint(
            "(kind = 'rule') = (alert_event_id IS NOT NULL)",
            name=op.f("ck_suggestion_rule_has_event"),
        ),
        sa.CheckConstraint(
            "(state = 'snoozed') = (snoozed_until IS NOT NULL)",
            name=op.f("ck_suggestion_snoozed_has_until"),
        ),
        sa.CheckConstraint(
            "note <> '' AND note = btrim(note)", name=op.f("ck_suggestion_note_trimmed")
        ),
        sa.CheckConstraint(
            "note IS NULL OR state = 'acted'", name=op.f("ck_suggestion_note_when_acted")
        ),
        sa.CheckConstraint(
            "state_changed_at >= created_at", name=op.f("ck_suggestion_changed_after_created")
        ),
        sa.ForeignKeyConstraint(
            ["alert_event_id"],
            ["alert_event.id"],
            name=op.f("fk_suggestion_alert_event_id_alert_event"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suggestion")),
        sa.UniqueConstraint("alert_event_id", name=op.f("uq_suggestion_alert_event_id")),
        sa.UniqueConstraint("key", name=op.f("uq_suggestion_key")),
    )
    op.create_table(
        "notification",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("suggestion_id", sa.Integer(), nullable=False),
        sa.Column(
            "channel",
            sa.Enum(
                "in_app", name="notificationchannel", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "delivered",
                "failed",
                name="notificationstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "(status = 'delivered') = (delivered_at IS NOT NULL)",
            name=op.f("ck_notification_delivered_has_time"),
        ),
        sa.CheckConstraint(
            "status <> 'failed' OR detail IS NOT NULL",
            name=op.f("ck_notification_failure_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["suggestion_id"],
            ["suggestion.id"],
            name=op.f("fk_notification_suggestion_id_suggestion"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification")),
        sa.UniqueConstraint("suggestion_id", "channel", name=op.f("uq_notification_suggestion_id")),
    )


def downgrade() -> None:
    op.drop_table("notification")
    op.drop_table("suggestion")
