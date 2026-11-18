"""add source documents

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_document",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_artifact_id", sa.Integer(), nullable=False),
        sa.Column("publisher", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("published_on", sa.Date(), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "publisher <> '' AND publisher = btrim(publisher)",
            name=op.f("ck_source_document_publisher_trimmed"),
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_source_document_sha256_is_lowercase_hex")
        ),
        sa.CheckConstraint(
            "title <> '' AND title = btrim(title)", name=op.f("ck_source_document_title_trimmed")
        ),
        sa.ForeignKeyConstraint(
            ["raw_artifact_id"],
            ["raw_artifact.id"],
            name=op.f("fk_source_document_raw_artifact_id_raw_artifact"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_document")),
        sa.UniqueConstraint("sha256", name=op.f("uq_source_document_sha256")),
    )
    op.create_table(
        "document_parse",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("parser", sa.String(length=200), nullable=False),
        sa.Column("parsed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("parser <> ''", name=op.f("ck_document_parse_parser_named")),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["source_document.id"],
            name=op.f("fk_document_parse_document_id_source_document"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_parse")),
        sa.UniqueConstraint("document_id", "parser", name="uq_document_parse_document_id_parser"),
    )
    op.create_table(
        "document_page",
        sa.Column("parse_id", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(), nullable=False),
        sa.CheckConstraint("page_number >= 1", name=op.f("ck_document_page_page_number_from_one")),
        sa.ForeignKeyConstraint(
            ["parse_id"],
            ["document_parse.id"],
            name=op.f("fk_document_page_parse_id_document_parse"),
        ),
        sa.PrimaryKeyConstraint("parse_id", "page_number", name=op.f("pk_document_page")),
    )


def downgrade() -> None:
    # Before any change: revision 0013 has nowhere to keep the library.
    documents, parses, pages = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM source_document), "
                "(SELECT count(*) FROM document_parse), (SELECT count(*) FROM document_page)"
            )
        )
        .one()
    )
    if documents or parses or pages:
        raise RuntimeError(
            f"{documents} source documents with {parses} parses and {pages} pages would be "
            "lost, which revision 0013 cannot store. Their files stay in the raw store. Remove "
            "the pages, then the parses, then the documents, first."
        )
    op.drop_table("document_page")
    op.drop_table("document_parse")
    op.drop_table("source_document")
