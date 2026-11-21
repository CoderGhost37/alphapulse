"""add alert rules state and events

Revision ID: 0042
Revises: 0041
Create Date: 2026-11-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "alert_rule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "condition",
            sa.Enum(
                "price_cross",
                "near_52w",
                "drawdown",
                "ema_cross",
                "rsi_reentry",
                "macd_cross",
                "volume_spike",
                name="rulecondition",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "scope",
            sa.Enum(
                "instrument",
                "watchlist",
                "holdings",
                "candidates",
                name="rulescope",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column(
            "book",
            sa.Enum(
                "long_term",
                "short_term",
                name="watchlistbook",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "cadence",
            sa.Enum("end_of_day", name="rulecadence", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column("cooldown_sessions", sa.Integer(), nullable=False),
        sa.Column("stop", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("version_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(scope = 'instrument') = (instrument_id IS NOT NULL)",
            name=op.f("ck_alert_rule_scope_target"),
        ),
        sa.CheckConstraint(
            "NOT enabled OR book <> 'short_term' OR stop IS NOT NULL",
            name=op.f("ck_alert_rule_short_term_has_stop"),
        ),
        sa.CheckConstraint(
            "name <> '' AND name = btrim(name)", name=op.f("ck_alert_rule_name_trimmed")
        ),
        sa.CheckConstraint(
            "stop IS NULL OR scope = 'instrument'",
            name=op.f("ck_alert_rule_stop_on_one_instrument"),
        ),
        sa.CheckConstraint(
            "cooldown_sessions >= 0 AND cooldown_sessions <= 250",
            name=op.f("ck_alert_rule_cooldown_in_range"),
        ),
        sa.CheckConstraint(
            "deleted_at IS NULL OR NOT enabled", name=op.f("ck_alert_rule_deleted_is_off")
        ),
        sa.CheckConstraint("stop > 0", name=op.f("ck_alert_rule_stop_positive")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_alert_rule_version_positive")),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_alert_rule_instrument_id_instrument"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_rule")),
    )
    op.create_table(
        "alert_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("session", sa.Date(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=True),
        sa.Column("rule", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_alert_event_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_alert_event_job_run_id_job_run")
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["alert_rule.id"], name=op.f("fk_alert_event_rule_id_alert_rule")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_event")),
        sa.UniqueConstraint("rule_id", "instrument_id", "session", name="uq_alert_event_dedupe"),
    )
    op.create_index("ix_alert_event_session", "alert_event", ["session"], unique=False)
    op.create_table(
        "alert_rule_state",
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("evaluated_through", sa.Date(), nullable=True),
        sa.Column(
            "phase",
            sa.Enum(
                "armed",
                "fired",
                "cooling_down",
                name="rulephase",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("fired_on", sa.Date(), nullable=True),
        sa.Column("suppressed", sa.Integer(), nullable=False),
        sa.Column("latest", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("latest_reason", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(phase = 'armed') OR fired_on IS NOT NULL",
            name=op.f("ck_alert_rule_state_fired_has_a_day"),
        ),
        sa.CheckConstraint(
            "evaluated_through >= starts_on", name=op.f("ck_alert_rule_state_evaluated_after_start")
        ),
        sa.CheckConstraint(
            "suppressed >= 0", name=op.f("ck_alert_rule_state_suppressed_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_alert_rule_state_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["alert_rule.id"],
            name=op.f("fk_alert_rule_state_rule_id_alert_rule"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("rule_id", "instrument_id", name=op.f("pk_alert_rule_state")),
    )


def downgrade() -> None:
    op.drop_table("alert_rule_state")
    op.drop_index("ix_alert_event_session", table_name="alert_event")
    op.drop_table("alert_event")
    op.drop_table("alert_rule")
