"""add listed action snapshot

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "listed_action_snapshot",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "dividend",
                "bonus",
                "split",
                "rights",
                name="listedaction",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("ex_date", sa.Date(), nullable=False),
        sa.Column("announced_on", sa.Date(), nullable=False),
        sa.Column("dividend_type", sa.String(length=40), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=False),
        sa.Column("ratio_from", sa.Integer(), nullable=True),
        sa.Column("ratio_to", sa.Integer(), nullable=True),
        sa.Column("rupees", sa.Numeric(precision=20, scale=8), nullable=True),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(kind = 'dividend') = (rupees IS NOT NULL)"
            " AND (kind = 'dividend') = (ratio_from IS NULL AND ratio_to IS NULL)"
            " AND (kind = 'dividend' OR dividend_type = '')",
            name=op.f("ck_listed_action_snapshot_fields_match_kind"),
        ),
        sa.CheckConstraint(
            "ratio_from > 0 AND ratio_to > 0", name=op.f("ck_listed_action_snapshot_ratio_positive")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_listed_action_snapshot_instrument_id_instrument"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_listed_action_snapshot_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint(
            "instrument_id",
            "kind",
            "ex_date",
            "announced_on",
            "dividend_type",
            "known_from",
            name=op.f("pk_listed_action_snapshot"),
        ),
    )


def downgrade() -> None:
    held = (
        op.get_bind().execute(sa.text("SELECT count(*) FROM listed_action_snapshot")).scalar_one()
    )
    if held:
        raise RuntimeError(
            f"{held} listed corporate actions would be lost, which revision 0027 cannot store. "
            "Upstox lists only the last 12 months, so they could not all be read again."
        )
    op.drop_table("listed_action_snapshot")
