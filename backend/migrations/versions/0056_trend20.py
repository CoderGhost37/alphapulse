"""trend 20 replaces trend and calm

The Trend 20 rule replaced Trend and Calm on 28 Nov 2026. The one review stored under the old
rule was its starting point, published after its 30-day window, so no order was ever sized from
it. Its members hold a Calm group the new rule does not have, so it and the old rule's runs are
removed, and the job stores a fresh starting point under the new rule. Reviews no longer move a
stock between groups, so `moved` goes too.

Revision ID: 0056
Revises: 0055
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DELETE FROM trendcalm_run")
    op.execute("DELETE FROM trendcalm_review")
    op.drop_column("trendcalm_review", "moved")


def downgrade() -> None:
    # The removed rows cannot come back. What a later rule stored has no group for a member,
    # which the old rule's reader needs, so it goes as well.
    op.execute("DELETE FROM trendcalm_run")
    op.execute("DELETE FROM trendcalm_review")
    op.add_column(
        "trendcalm_review",
        sa.Column("moved", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    )
