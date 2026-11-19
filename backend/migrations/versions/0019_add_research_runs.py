"""add research runs

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "research_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("job_run_id", sa.Integer(), nullable=True),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "fingerprint ~ '^[0-9a-f]{64}$'", name=op.f("ck_research_run_fingerprint_hex")
        ),
        sa.CheckConstraint("method <> ''", name=op.f("ck_research_run_method_named")),
        sa.ForeignKeyConstraint(
            ["job_run_id"], ["job_run.id"], name=op.f("fk_research_run_job_run_id_job_run")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_run")),
    )
    op.create_index("ix_research_run_taken_at", "research_run", ["taken_at"], unique=False)
    op.create_table(
        "research_run_factor",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column(
            "factor",
            sa.Enum(
                "macro_tailwind",
                "activity_acceleration",
                "earnings_momentum",
                "relative_strength",
                "valuation",
                "breadth",
                "foreign_flows",
                name="factor",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("weight", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "not_built",
                "scored",
                "too_few",
                "no_spread",
                name="factorrunstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "z_kind",
            sa.Enum(
                "across_sectors",
                "own_history",
                name="zkind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "scale_rule",
            sa.Enum("mad", "mean_ad", name="scalerule", native_enum=False, create_constraint=True),
            nullable=True,
        ),
        sa.Column("values_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(scale_rule IS NOT NULL) = (status = 'scored')",
            name=op.f("ck_research_run_factor_rule_when_scored"),
        ),
        sa.CheckConstraint(
            "status <> 'not_built' OR values_count = 0",
            name=op.f("ck_research_run_factor_unbuilt_has_no_values"),
        ),
        sa.CheckConstraint(
            "values_count >= 0", name=op.f("ck_research_run_factor_values_count_not_negative")
        ),
        sa.CheckConstraint(
            "weight >= 0 AND weight <= 10", name=op.f("ck_research_run_factor_weight_in_range")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["research_run.id"], name=op.f("fk_research_run_factor_run_id_research_run")
        ),
        sa.PrimaryKeyConstraint("run_id", "factor", name=op.f("pk_research_run_factor")),
    )
    op.create_table(
        "sector_score",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column("composite", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("weight_used", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("factors_used", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(composite IS NULL) = (weight_used = 0)",
            name=op.f("ck_sector_score_composite_when_weighted"),
        ),
        sa.CheckConstraint(
            "factors_used >= 0", name=op.f("ck_sector_score_factors_used_not_negative")
        ),
        sa.CheckConstraint(
            "weight_used >= 0", name=op.f("ck_sector_score_weight_used_not_negative")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["research_run.id"], name=op.f("fk_sector_score_run_id_research_run")
        ),
        sa.ForeignKeyConstraint(
            ["sector_code"], ["sector.code"], name=op.f("fk_sector_score_sector_code_sector")
        ),
        sa.PrimaryKeyConstraint("run_id", "sector_code", name=op.f("pk_sector_score")),
    )
    op.create_table(
        "sector_factor_value",
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(), nullable=False),
        sa.Column(
            "factor",
            sa.Enum(
                "macro_tailwind",
                "activity_acceleration",
                "earnings_momentum",
                "relative_strength",
                "valuation",
                "breadth",
                "foreign_flows",
                name="factor",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "scored",
                "unscored",
                "skipped",
                "missing",
                name="valuestatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("detail", sa.String(), nullable=True),
        sa.Column("raw", sa.Numeric(precision=30, scale=12), nullable=True),
        sa.Column("center", sa.Numeric(precision=30, scale=12), nullable=True),
        sa.Column("scale", sa.Numeric(precision=30, scale=12), nullable=True),
        sa.Column("z", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("contribution", sa.Numeric(precision=6, scale=4), nullable=True),
        sa.Column("inputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "(raw IS NULL) = (status = 'missing')",
            name=op.f("ck_sector_factor_value_raw_unless_missing"),
        ),
        sa.CheckConstraint(
            "num_nulls(center, scale, z, contribution) "
            "= CASE WHEN status = 'scored' THEN 0 ELSE 4 END",
            name=op.f("ck_sector_factor_value_terms_when_scored"),
        ),
        sa.CheckConstraint(
            "status = 'scored' OR detail IS NOT NULL",
            name=op.f("ck_sector_factor_value_unscored_says_why"),
        ),
        sa.CheckConstraint("scale > 0", name=op.f("ck_sector_factor_value_scale_positive")),
        sa.CheckConstraint("z BETWEEN -3 AND 3", name=op.f("ck_sector_factor_value_z_clipped")),
        sa.ForeignKeyConstraint(
            ["run_id", "factor"],
            ["research_run_factor.run_id", "research_run_factor.factor"],
            name=op.f("fk_sector_factor_value_run_id_research_run_factor"),
        ),
        sa.ForeignKeyConstraint(
            ["sector_code"], ["sector.code"], name=op.f("fk_sector_factor_value_sector_code_sector")
        ),
        sa.PrimaryKeyConstraint(
            "run_id", "sector_code", "factor", name=op.f("pk_sector_factor_value")
        ),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM research_run")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} research runs would be lost, which revision 0018 cannot store. "
            "Remove them first."
        )
    op.drop_table("sector_factor_value")
    op.drop_table("sector_score")
    op.drop_table("research_run_factor")
    op.drop_index("ix_research_run_taken_at", table_name="research_run")
    op.drop_table("research_run")
