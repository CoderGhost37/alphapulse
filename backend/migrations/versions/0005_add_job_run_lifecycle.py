"""add job run lifecycle

A run can now wait for the worker (`pending`, from the API) or be turned away because another
run of the job holds its lock (`skipped`). Neither has started, so `started_at` becomes
nullable and `requested_at` records when the row appeared.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CHECKS = {
    "jobstatus": "status IN ('running', 'succeeded', 'failed')",
    "finished_unless_running": "(status = 'running') = (finished_at IS NULL)",
    "failure_has_error": "status <> 'failed' OR error IS NOT NULL",
}
NEW_CHECKS = {
    "jobstatus": "status IN ('pending', 'running', 'succeeded', 'failed', 'skipped')",
    "started_when_run": "(started_at IS NULL) = (status IN ('pending', 'skipped'))",
    "finished_when_done": "(finished_at IS NULL) = (status IN ('pending', 'running'))",
    "outcome_has_reason": "status NOT IN ('failed', 'skipped') OR error IS NOT NULL",
    "only_requests_wait": "status <> 'pending' OR trigger = 'manual'",
}


def _swap_checks(drop: dict[str, str], create: dict[str, str]) -> None:
    for name in drop:
        op.drop_constraint(op.f(f"ck_job_run_{name}"), "job_run", type_="check")
    for name, condition in create.items():
        op.create_check_constraint(op.f(f"ck_job_run_{name}"), "job_run", condition)


def upgrade() -> None:
    op.add_column(
        "job_run",
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute("UPDATE job_run SET requested_at = started_at")
    op.alter_column(
        "job_run",
        "started_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=True,
        server_default=None,
    )
    _swap_checks(OLD_CHECKS, NEW_CHECKS)
    op.drop_index(op.f("ix_job_run_job_name_started_at"), table_name="job_run")
    op.create_index("ix_job_run_job_name_id", "job_run", ["job_name", "id"], unique=False)
    op.create_index(
        "uq_job_run_pending",
        "job_run",
        ["job_name"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_run WHERE status IN ('pending', 'skipped')")
    op.drop_index(
        "uq_job_run_pending", table_name="job_run", postgresql_where=sa.text("status = 'pending'")
    )
    op.drop_index("ix_job_run_job_name_id", table_name="job_run")
    op.create_index(
        op.f("ix_job_run_job_name_started_at"), "job_run", ["job_name", "started_at"], unique=False
    )
    _swap_checks(NEW_CHECKS, OLD_CHECKS)
    op.alter_column(
        "job_run",
        "started_at",
        existing_type=postgresql.TIMESTAMP(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.drop_column("job_run", "requested_at")
