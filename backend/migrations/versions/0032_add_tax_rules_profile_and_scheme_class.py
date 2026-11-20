"""add tax rules, profile and scheme tax class

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-20 21:55:17.148516
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tax_profile",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column(
            "residency",
            sa.Enum(
                "resident",
                "non_resident",
                name="taxresidency",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "regime",
            sa.Enum("new", "old", name="taxregime", native_enum=False, create_constraint=True),
            nullable=False,
        ),
        sa.Column("slab_percent", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("surcharge_percent", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("cess_percent", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("financial_year", sa.Integer(), nullable=False),
        sa.Column("realised_stcg_equity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realised_ltcg_equity", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realised_stcg_slab", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("realised_ltcg_other", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("short_term_loss_carried", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("long_term_loss_carried", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "cess_percent BETWEEN 0 AND 100", name=op.f("ck_tax_profile_cess_in_range")
        ),
        sa.CheckConstraint(
            "financial_year BETWEEN 2000 AND 2100", name=op.f("ck_tax_profile_year_in_range")
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_tax_profile_one_row")),
        sa.CheckConstraint(
            "short_term_loss_carried >= 0 AND long_term_loss_carried >= 0",
            name=op.f("ck_tax_profile_losses_not_negative"),
        ),
        sa.CheckConstraint(
            "slab_percent BETWEEN 0 AND 100", name=op.f("ck_tax_profile_slab_in_range")
        ),
        sa.CheckConstraint(
            "surcharge_percent BETWEEN 0 AND 100", name=op.f("ck_tax_profile_surcharge_in_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_profile")),
    )
    op.create_table(
        "tax_rule",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column(
            "asset_class",
            sa.Enum(
                "listed_equity_share",
                "equity_oriented_fund",
                "specified_debt_fund",
                "other_fund_listed",
                "other_fund_unlisted",
                "gold_silver_etf",
                name="taxassetclass",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "term",
            sa.Enum("short", "long", name="taxterm", native_enum=False, create_constraint=True),
            nullable=True,
        ),
        sa.Column("long_term_after_months", sa.Integer(), nullable=True),
        sa.Column(
            "rate_kind",
            sa.Enum(
                "percent", "slab", name="taxratekind", native_enum=False, create_constraint=True
            ),
            nullable=True,
        ),
        sa.Column("rate_percent", sa.Numeric(precision=6, scale=3), nullable=True),
        sa.Column("indexation", sa.Boolean(), nullable=False),
        sa.Column("exemption", sa.Numeric(precision=18, scale=4), nullable=True),
        sa.Column("transfer_from", sa.Date(), nullable=True),
        sa.Column("transfer_before", sa.Date(), nullable=True),
        sa.Column("acquired_from", sa.Date(), nullable=True),
        sa.Column("acquired_before", sa.Date(), nullable=True),
        sa.Column("section", sa.String(), nullable=False),
        sa.Column("note", sa.String(), nullable=True),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "verified",
                "needs_review",
                name="taxrulestatus",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("verified_on", sa.Date(), nullable=True),
        sa.Column("review_reason", sa.String(), nullable=True),
        sa.Column("recheck_due_since", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(status = 'needs_review') = (review_reason IS NOT NULL)",
            name=op.f("ck_tax_rule_review_has_reason"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(sources) = 'array' AND jsonb_array_length(sources) > 0",
            name=op.f("ck_tax_rule_has_sources"),
        ),
        sa.CheckConstraint(
            "rate_kind <> 'percent' OR rate_percent IS NOT NULL",
            name=op.f("ck_tax_rule_percent_kind_has_rate"),
        ),
        sa.CheckConstraint(
            "rate_kind = 'percent' OR rate_percent IS NULL",
            name=op.f("ck_tax_rule_percent_has_kind"),
        ),
        sa.CheckConstraint(
            "status <> 'verified' OR (verified_on IS NOT NULL AND term IS NOT NULL "
            "AND rate_kind IS NOT NULL)",
            name=op.f("ck_tax_rule_verified_is_complete"),
        ),
        sa.CheckConstraint(
            "term <> 'long' OR long_term_after_months IS NOT NULL",
            name=op.f("ck_tax_rule_long_term_has_period"),
        ),
        sa.CheckConstraint(
            "acquired_before > acquired_from", name=op.f("ck_tax_rule_acquired_range_ordered")
        ),
        sa.CheckConstraint("exemption >= 0", name=op.f("ck_tax_rule_exemption_not_negative")),
        sa.CheckConstraint("long_term_after_months > 0", name=op.f("ck_tax_rule_period_positive")),
        sa.CheckConstraint(
            "rate_percent BETWEEN 0 AND 100", name=op.f("ck_tax_rule_rate_in_range")
        ),
        sa.CheckConstraint(
            "transfer_before > transfer_from", name=op.f("ck_tax_rule_transfer_range_ordered")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_rule")),
        sa.UniqueConstraint("code", name=op.f("uq_tax_rule_code")),
    )
    op.create_table(
        "scheme_tax_class",
        sa.Column("scheme_id", sa.Integer(), nullable=False),
        sa.Column(
            "derived_class",
            sa.Enum(
                "equity_oriented_fund",
                "specified_debt_fund",
                "other_fund_listed",
                "other_fund_unlisted",
                "gold_silver_etf",
                "needs_review",
                name="schemetaxclass",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("basis", sa.String(), nullable=False),
        sa.Column("derived_reason", sa.String(), nullable=False),
        sa.Column("lock_in_months", sa.Integer(), nullable=True),
        sa.Column(
            "override_class",
            sa.Enum(
                "equity_oriented_fund",
                "specified_debt_fund",
                "other_fund_listed",
                "other_fund_unlisted",
                "gold_silver_etf",
                "needs_review",
                name="override_class",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=True,
        ),
        sa.Column("override_reason", sa.String(), nullable=True),
        sa.Column("overridden_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("classified_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "override_class <> 'needs_review'", name=op.f("ck_scheme_tax_class_override_is_a_class")
        ),
        sa.CheckConstraint(
            "(override_class IS NULL) = (overridden_at IS NULL)",
            name=op.f("ck_scheme_tax_class_override_has_time"),
        ),
        sa.CheckConstraint(
            "(override_class IS NULL) = (override_reason IS NULL)",
            name=op.f("ck_scheme_tax_class_override_has_reason"),
        ),
        sa.CheckConstraint("lock_in_months > 0", name=op.f("ck_scheme_tax_class_lock_in_positive")),
        sa.ForeignKeyConstraint(
            ["scheme_id"],
            ["scheme.id"],
            name=op.f("fk_scheme_tax_class_scheme_id_scheme"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("scheme_id", name=op.f("pk_scheme_tax_class")),
    )
    # The plan's profile (docs/plan-fable.md, Decisions: Tax profile): a resident individual on
    # the new regime, slab 25%, no surcharge, 4% cess, no gains realised in FY 2026-27 and no
    # losses carried forward. Written here once; Kushagra edits it in Settings.
    op.execute(
        "INSERT INTO tax_profile (id, residency, regime, slab_percent, surcharge_percent, "
        "cess_percent, financial_year, realised_stcg_equity, realised_ltcg_equity, "
        "realised_stcg_slab, realised_ltcg_other, short_term_loss_carried, "
        "long_term_loss_carried, updated_at) "
        "VALUES (1, 'resident', 'new', 25, 0, 4, 2026, 0, 0, 0, 0, 0, 0, now())"
    )


def downgrade() -> None:
    op.drop_table("scheme_tax_class")
    op.drop_table("tax_rule")
    op.drop_table("tax_profile")
