"""add per sector scale rule

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_RULES = ("mad", "mean_ad")
NEW_RULES = (*OLD_RULES, "per_sector")


def _swap_rule_check(values: Sequence[str]) -> None:
    # Autogenerate does not see a changed CHECK on an existing table, so swap it by hand.
    name = op.f("ck_research_run_factor_scalerule")
    op.drop_constraint(name, "research_run_factor", type_="check")
    allowed = ", ".join(f"'{value}'" for value in values)
    op.create_check_constraint(name, "research_run_factor", f"scale_rule IN ({allowed})")


def _rule_length(values: Sequence[str]) -> sa.String:
    return sa.String(length=max(len(value) for value in values))


def upgrade() -> None:
    op.alter_column(
        "research_run_factor",
        "scale_rule",
        type_=_rule_length(NEW_RULES),
        existing_type=_rule_length(OLD_RULES),
        existing_nullable=True,
    )
    _swap_rule_check(NEW_RULES)


def downgrade() -> None:
    held = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM research_run_factor WHERE scale_rule = 'per_sector'")
    )
    if held:
        raise RuntimeError(
            f"{held} research run factors were scored against each sector's own history, "
            "which revision 0023 cannot store. Remove those runs first."
        )
    _swap_rule_check(OLD_RULES)
    op.alter_column(
        "research_run_factor",
        "scale_rule",
        type_=_rule_length(OLD_RULES),
        existing_type=_rule_length(NEW_RULES),
        existing_nullable=True,
    )
