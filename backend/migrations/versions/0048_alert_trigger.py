"""Record stop alerts separately from a rule's end-of-day condition."""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("alert_event", sa.Column("traded_at", sa.DateTime(timezone=True)))
    op.add_column(
        "alert_event",
        sa.Column(
            "trigger",
            sa.Enum(
                "condition", "stop", name="alerttrigger", native_enum=False, create_constraint=True
            ),
            server_default=sa.text("'condition'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_alert_event_trigger_trade"),
        "alert_event",
        "(trigger = 'stop') = (traded_at IS NOT NULL)",
    )
    op.drop_constraint("uq_alert_event_dedupe", "alert_event", type_="unique")
    op.create_unique_constraint(
        "uq_alert_event_dedupe", "alert_event", ["rule_id", "instrument_id", "session", "trigger"]
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM alert_event WHERE trigger = 'stop')")
    ):
        raise RuntimeError("Cannot downgrade while live stop alerts are stored.")
    op.drop_constraint("uq_alert_event_dedupe", "alert_event", type_="unique")
    op.create_unique_constraint(
        "uq_alert_event_dedupe", "alert_event", ["rule_id", "instrument_id", "session"]
    )
    op.drop_constraint(op.f("ck_alert_event_trigger_trade"), "alert_event", type_="check")
    op.drop_column("alert_event", "trigger")
    op.drop_column("alert_event", "traded_at")
