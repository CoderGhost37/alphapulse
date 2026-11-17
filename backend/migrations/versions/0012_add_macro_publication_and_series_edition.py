"""add macro publication and series edition

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "macro_publication",
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("published_on", sa.Date(), nullable=False),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_macro_publication_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("raw_artifact_id", name=op.f("pk_macro_publication")),
    )
    op.create_table(
        "macro_series_edition",
        sa.Column("series_id", sa.Integer(), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("definition", sa.String(), nullable=False),
        sa.Column("attribution", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["macro_publication.raw_artifact_id"],
            name=op.f("fk_macro_series_edition_raw_artifact_id_macro_publication"),
        ),
        sa.ForeignKeyConstraint(
            ["series_id"],
            ["macro_series.id"],
            name=op.f("fk_macro_series_edition_series_id_macro_series"),
        ),
        sa.PrimaryKeyConstraint("series_id", "known_from", name=op.f("pk_macro_series_edition")),
    )


def downgrade() -> None:
    # Before any change: revision 0011 has nowhere to keep what each captured file said.
    editions, publications = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM macro_series_edition), "
                "(SELECT count(*) FROM macro_publication)"
            )
        )
        .one()
    )
    if editions or publications:
        raise RuntimeError(
            f"{editions} series editions and {publications} publications would be lost, which "
            "revision 0011 cannot store. Their files stay in the raw store. Remove the editions, "
            "then the publications, first."
        )
    op.drop_table("macro_series_edition")
    op.drop_table("macro_publication")
