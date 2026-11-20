"""add watchlist entry

Revision ID: 0033
Revises: 0032
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "watchlist_entry",
        sa.Column("instrument_id", sa.Integer(), nullable=False),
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
            "origin",
            sa.Enum(
                "candidate",
                "manual",
                name="watchlistorigin",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "note <> '' AND note = btrim(note)", name=op.f("ck_watchlist_entry_note_trimmed")
        ),
        sa.CheckConstraint(
            "removed_at >= added_at", name=op.f("ck_watchlist_entry_removed_after_added")
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instrument.id"],
            name=op.f("fk_watchlist_entry_instrument_id_instrument"),
        ),
        sa.PrimaryKeyConstraint("instrument_id", name=op.f("pk_watchlist_entry")),
    )
    # A name already moved to watchlist on the candidate board joins the long-term book, as a
    # move does from now on.
    op.execute(
        "INSERT INTO watchlist_entry (instrument_id, book, origin, added_at) "
        "SELECT instrument_id, 'long_term', 'candidate', changed_at FROM candidate "
        "WHERE state = 'watchlist'"
    )


def downgrade() -> None:
    stored = op.get_bind().execute(sa.text("SELECT count(*) FROM watchlist_entry")).scalar_one()
    if stored:
        raise RuntimeError(
            f"{stored} watchlist entries, their books and notes would be lost, which revision "
            "0032 cannot store. Copy them out and delete them first."
        )
    op.drop_table("watchlist_entry")
