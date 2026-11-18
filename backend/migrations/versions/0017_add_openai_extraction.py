"""add openai extraction

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "extraction_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("parse_id", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=60), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "sending",
                "done",
                "failed",
                name="extractionstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "outcome",
            sa.Enum(
                "proposals",
                "empty",
                "api_error",
                "incomplete",
                "refusal",
                "malformed",
                "schema_invalid",
                "over_cap",
                "not_sendable",
                "too_long",
                "no_answer",
                name="extractionoutcome",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("reserved_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("response_text", sa.String(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (status IN ('queued', 'sending'))",
            name=op.f("ck_extraction_run_finished_when_ended"),
        ),
        sa.CheckConstraint(
            "(outcome IS NULL) = (status IN ('queued', 'sending'))",
            name=op.f("ck_extraction_run_outcome_when_ended"),
        ),
        sa.CheckConstraint(
            "outcome NOT IN ('over_cap', 'not_sendable', 'too_long') OR sent_at IS NULL",
            name=op.f("ck_extraction_run_refused_runs_were_not_sent"),
        ),
        sa.CheckConstraint(
            "status <> 'done' OR outcome IN ('proposals', 'empty')",
            name=op.f("ck_extraction_run_done_has_an_answer"),
        ),
        sa.CheckConstraint(
            "status <> 'queued' OR sent_at IS NULL",
            name=op.f("ck_extraction_run_queued_was_not_sent"),
        ),
        sa.CheckConstraint(
            "status <> 'sending' OR sent_at IS NOT NULL",
            name=op.f("ck_extraction_run_sending_was_sent"),
        ),
        sa.CheckConstraint(
            "(sent_at IS NULL) = (reserved_usd IS NULL)",
            name=op.f("ck_extraction_run_sent_runs_hold_a_reservation"),
        ),
        sa.CheckConstraint(
            "cost_usd IS NULL OR sent_at IS NOT NULL",
            name=op.f("ck_extraction_run_cost_only_when_sent"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["source_document.id"],
            name=op.f("fk_extraction_run_document_id_source_document"),
        ),
        sa.ForeignKeyConstraint(
            ["parse_id"],
            ["document_parse.id"],
            name=op.f("fk_extraction_run_parse_id_document_parse"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_run")),
    )
    op.create_index(
        "ix_extraction_run_live",
        "extraction_run",
        ["parse_id", "prompt_version", "model"],
        unique=True,
        postgresql_where=sa.text("status <> 'failed'"),
    )
    op.create_table(
        "extraction_proposal",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column(
            "geography",
            sa.Enum(
                "global", "india", name="themegeography", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column(
            "driver",
            sa.Enum(
                "rates",
                "inflation",
                "growth",
                "commodity",
                "currency",
                "trade",
                "fiscal",
                "regulation",
                "geopolitics",
                "weather",
                name="themedriver",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "direction",
            sa.Enum("up", "down", name="themedirection", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column(
            "horizon",
            sa.Enum(
                "under_6_months",
                "6_to_18_months",
                "over_18_months",
                name="themehorizon",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "stage",
            sa.Enum(
                "emerging",
                "underway",
                "mature",
                "fading",
                name="themestage",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "awaiting_review",
                "auto_rejected",
                "accepted",
                "added_to_theme",
                "rejected",
                name="proposalstatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reasons", sa.String(), nullable=True),
        sa.Column("theme_id", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(decided_at IS NULL) = (status IN ('awaiting_review', 'auto_rejected'))",
            name=op.f("ck_extraction_proposal_decided_when_reviewed"),
        ),
        sa.CheckConstraint(
            "(status = 'auto_rejected') = (reasons IS NOT NULL)",
            name=op.f("ck_extraction_proposal_reasons_when_auto_rejected"),
        ),
        sa.CheckConstraint(
            "(status IN ('accepted', 'added_to_theme')) = (theme_id IS NOT NULL)",
            name=op.f("ck_extraction_proposal_taken_names_a_theme"),
        ),
        sa.CheckConstraint("title <> ''", name=op.f("ck_extraction_proposal_title_not_empty")),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["extraction_run.id"],
            name=op.f("fk_extraction_proposal_run_id_extraction_run"),
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["theme.id"], name=op.f("fk_extraction_proposal_theme_id_theme")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_proposal")),
    )
    op.create_index(
        "ix_extraction_proposal_run_ordinal",
        "extraction_proposal",
        ["run_id", "ordinal"],
        unique=True,
    )
    op.create_table(
        "extraction_quote",
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("quote", sa.String(), nullable=False),
        sa.Column("result", sa.String(length=40), nullable=False),
        sa.Column("match_start", sa.Integer(), nullable=True),
        sa.Column("match_end", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "(result = 'found') = (match_start IS NOT NULL AND match_end IS NOT NULL)",
            name=op.f("ck_extraction_quote_span_when_found"),
        ),
        sa.CheckConstraint(
            "match_start IS NULL OR match_end > match_start",
            name=op.f("ck_extraction_quote_span_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["extraction_proposal.id"],
            name=op.f("fk_extraction_quote_proposal_id_extraction_proposal"),
        ),
        sa.PrimaryKeyConstraint("proposal_id", "ordinal", name=op.f("pk_extraction_quote")),
    )
    op.create_table(
        "extraction_sector",
        sa.Column("proposal_id", sa.Integer(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("sector_code", sa.String(length=40), nullable=False),
        sa.Column("positive", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["proposal_id"],
            ["extraction_proposal.id"],
            name=op.f("fk_extraction_sector_proposal_id_extraction_proposal"),
        ),
        sa.PrimaryKeyConstraint("proposal_id", "ordinal", name=op.f("pk_extraction_sector")),
    )
    op.add_column(
        "source_document",
        sa.Column("may_send", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    # Before any change: revision 0016 has nowhere to keep runs or their spend.
    runs, sendable = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM extraction_run), "
                "(SELECT count(*) FROM source_document WHERE may_send)"
            )
        )
        .one()
    )
    if runs or sendable:
        raise RuntimeError(
            f"{runs} extraction runs and {sendable} documents marked as safe to send would be "
            "lost, which revision 0016 cannot store. Remove the runs and clear the marks first."
        )
    op.drop_column("source_document", "may_send")
    op.drop_table("extraction_sector")
    op.drop_table("extraction_quote")
    op.drop_index("ix_extraction_proposal_run_ordinal", table_name="extraction_proposal")
    op.drop_table("extraction_proposal")
    op.drop_index(
        "ix_extraction_run_live",
        table_name="extraction_run",
        postgresql_where=sa.text("status <> 'failed'"),
    )
    op.drop_table("extraction_run")
