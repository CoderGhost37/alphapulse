"""add candidate and thesis

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "candidate",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "researching",
                "candidate",
                "watchlist",
                "rejected",
                name="candidatestate",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reject_reason", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "(state = 'rejected') = (reject_reason IS NOT NULL)",
            name=op.f("ck_candidate_reason_when_rejected"),
        ),
        sa.CheckConstraint(
            "reject_reason <> '' AND reject_reason = btrim(reject_reason)",
            name=op.f("ck_candidate_reject_reason_trimmed"),
        ),
        sa.CheckConstraint(
            "changed_at >= started_at", name=op.f("ck_candidate_changed_after_start")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"], ["instrument.id"], name=op.f("fk_candidate_instrument_id_instrument")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["research_run.id"], name=op.f("fk_candidate_run_id_research_run")
        ),
        sa.PrimaryKeyConstraint("instrument_id", name=op.f("pk_candidate")),
    )
    op.create_table(
        "thesis",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
        sa.Column("why_company", sa.String(length=2000), nullable=True),
        sa.Column("why_now", sa.String(length=2000), nullable=True),
        sa.Column("must_go_right", sa.String(length=2000), nullable=True),
        sa.Column("proves_wrong", sa.String(length=2000), nullable=True),
        sa.Column("exit_triggers", sa.String(length=2000), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "exit_triggers <> '' AND exit_triggers = btrim(exit_triggers)",
            name=op.f("ck_thesis_exit_triggers_trimmed"),
        ),
        sa.CheckConstraint(
            "must_go_right <> '' AND must_go_right = btrim(must_go_right)",
            name=op.f("ck_thesis_must_go_right_trimmed"),
        ),
        sa.CheckConstraint(
            "proves_wrong <> '' AND proves_wrong = btrim(proves_wrong)",
            name=op.f("ck_thesis_proves_wrong_trimmed"),
        ),
        sa.CheckConstraint(
            "why_company <> '' AND why_company = btrim(why_company)",
            name=op.f("ck_thesis_why_company_trimmed"),
        ),
        sa.CheckConstraint(
            "why_now <> '' AND why_now = btrim(why_now)", name=op.f("ck_thesis_why_now_trimmed")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["candidate.instrument_id"],
            name=op.f("fk_thesis_instrument_id_candidate"),
        ),
        sa.PrimaryKeyConstraint("instrument_id", name=op.f("pk_thesis")),
    )


def downgrade() -> None:
    held = op.get_bind().execute(sa.text("SELECT count(*) FROM candidate")).scalar_one()
    if held:
        raise RuntimeError(
            f"{held} candidates and their theses would be lost, which revision 0026 cannot "
            "store. Copy them out and delete them first."
        )
    op.drop_table("thesis")
    op.drop_table("candidate")
