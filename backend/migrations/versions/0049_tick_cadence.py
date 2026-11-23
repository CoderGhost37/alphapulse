"""Allow an opt-in tick cadence for price-cross rules on one instrument."""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def _check(name: str, table: str, condition: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, condition)


def upgrade() -> None:
    _check("ck_alert_rule_rulecadence", "alert_rule", "cadence IN ('end_of_day', 'tick')")
    op.create_check_constraint(
        op.f("ck_alert_rule_tick_price_cross"),
        "alert_rule",
        "cadence <> 'tick' OR (scope = 'instrument' AND condition = 'price_cross')",
    )
    _check("ck_alert_event_alerttrigger", "alert_event", "trigger IN ('condition', 'stop', 'tick')")
    _check(
        "ck_alert_event_trigger_trade",
        "alert_event",
        "(trigger IN ('stop', 'tick')) = (traded_at IS NOT NULL)",
    )


def downgrade() -> None:
    connection = op.get_bind()
    rules = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM alert_rule WHERE cadence = 'tick')")
    )
    events = connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM alert_event WHERE trigger = 'tick')")
    )
    if rules or events:
        raise RuntimeError("Cannot downgrade while tick rules or alerts are stored.")
    _check(
        "ck_alert_event_trigger_trade",
        "alert_event",
        "(trigger = 'stop') = (traded_at IS NOT NULL)",
    )
    _check("ck_alert_event_alerttrigger", "alert_event", "trigger IN ('condition', 'stop')")
    op.drop_constraint(op.f("ck_alert_rule_tick_price_cross"), "alert_rule", type_="check")
    _check("ck_alert_rule_rulecadence", "alert_rule", "cadence IN ('end_of_day')")
