from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Money
from alphapulse.models.enums import (
    ExitLoadUnit,
    SchemeTaxClass,
    TaxAssetClass,
    TaxRateKind,
    TaxRegime,
    TaxResidency,
    TaxRuleStatus,
    TaxTerm,
)

# A percent to three places, such as 12.5.
Percent = Numeric(6, 3)


class TaxRule(Base):
    """One dated capital-gains rule: what it applies to, when, the rate and its official source.
    `alphapulse.tax.rules.SEEDED_RULES` is the list; `alphapulse tax seed-rules` writes it here.
    """

    __tablename__ = "tax_rule"
    __table_args__ = (
        CheckConstraint(
            "status <> 'verified' OR (verified_on IS NOT NULL AND term IS NOT NULL "
            "AND rate_kind IS NOT NULL)",
            name="verified_is_complete",
        ),
        CheckConstraint(
            "(status = 'needs_review') = (review_reason IS NOT NULL)", name="review_has_reason"
        ),
        CheckConstraint("rate_kind = 'percent' OR rate_percent IS NULL", name="percent_has_kind"),
        CheckConstraint(
            "rate_kind <> 'percent' OR rate_percent IS NOT NULL", name="percent_kind_has_rate"
        ),
        CheckConstraint("rate_percent BETWEEN 0 AND 100", name="rate_in_range"),
        CheckConstraint(
            "term <> 'long' OR long_term_after_months IS NOT NULL", name="long_term_has_period"
        ),
        CheckConstraint("long_term_after_months > 0", name="period_positive"),
        CheckConstraint("exemption >= 0", name="exemption_not_negative"),
        CheckConstraint("transfer_before > transfer_from", name="transfer_range_ordered"),
        CheckConstraint("acquired_before > acquired_from", name="acquired_range_ordered"),
        CheckConstraint(
            "jsonb_typeof(sources) = 'array' AND jsonb_array_length(sources) > 0",
            name="has_sources",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stable across reseeds, such as `listed_equity_share.stcg.2024-07-23`.
    code: Mapped[str] = mapped_column(unique=True)
    asset_class: Mapped[TaxAssetClass]
    # Null only on a rule that needs review and whose treatment is not settled.
    term: Mapped[TaxTerm | None]
    # Held for more than this many calendar months is long-term. Null: never long-term.
    long_term_after_months: Mapped[int | None]
    rate_kind: Mapped[TaxRateKind | None]
    rate_percent: Mapped[Decimal | None] = mapped_column(Percent)
    indexation: Mapped[bool]
    # Rupees a financial year, across every gain of this kind.
    exemption: Mapped[Money | None]
    # By transfer date: from is inclusive, before is exclusive. Null is open.
    transfer_from: Mapped[date | None]
    transfer_before: Mapped[date | None]
    acquired_from: Mapped[date | None]
    acquired_before: Mapped[date | None]
    section: Mapped[str]
    note: Mapped[str | None]
    # [{"url": ..., "passage": ...}], the passage verbatim from the page.
    sources: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[TaxRuleStatus]
    verified_on: Mapped[date | None]
    review_reason: Mapped[str | None]
    # Set every 1 April by `tax_rules_recheck`; a reseed verified on or after it clears it.
    recheck_due_since: Mapped[date | None]
    updated_at: Mapped[datetime]


class TaxProfile(Base):
    """Kushagra's tax position, which the sell preview reads. There is one row."""

    __tablename__ = "tax_profile"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("slab_percent BETWEEN 0 AND 100", name="slab_in_range"),
        CheckConstraint("surcharge_percent BETWEEN 0 AND 100", name="surcharge_in_range"),
        CheckConstraint("cess_percent BETWEEN 0 AND 100", name="cess_in_range"),
        CheckConstraint("financial_year BETWEEN 2000 AND 2100", name="year_in_range"),
        CheckConstraint(
            "short_term_loss_carried >= 0 AND long_term_loss_carried >= 0",
            name="losses_not_negative",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    residency: Mapped[TaxResidency]
    regime: Mapped[TaxRegime]
    slab_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    surcharge_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    cess_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    # The financial year the realised gains below belong to, by its first year: 2026 is FY
    # 2026-27.
    financial_year: Mapped[int]
    # Net gains realised so far in that year, by how they are taxed. A net loss is negative.
    realised_stcg_equity: Mapped[Money]
    realised_ltcg_equity: Mapped[Money]
    realised_stcg_slab: Mapped[Money]
    realised_ltcg_other: Mapped[Money]
    short_term_loss_carried: Mapped[Money]
    long_term_loss_carried: Mapped[Money]
    updated_at: Mapped[datetime]


class SchemeTaxClassification(Base):
    """A scheme's tax class worked out from its SEBI category, and Kushagra's override."""

    __tablename__ = "scheme_tax_class"
    __table_args__ = (
        CheckConstraint("override_class <> 'needs_review'", name="override_is_a_class"),
        CheckConstraint(
            "(override_class IS NULL) = (override_reason IS NULL)", name="override_has_reason"
        ),
        CheckConstraint(
            "(override_class IS NULL) = (overridden_at IS NULL)", name="override_has_time"
        ),
        CheckConstraint("lock_in_months > 0", name="lock_in_positive"),
    )

    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("scheme.id", ondelete="CASCADE"), primary_key=True
    )
    derived_class: Mapped[SchemeTaxClass]
    # The category text the class was worked out from, or empty when AMFI gave none.
    basis: Mapped[str]
    # Why the category gives that class.
    derived_reason: Mapped[str]
    # ELSS units cannot be redeemed for this long after allotment.
    lock_in_months: Mapped[int | None]
    # Named apart from `derived_class`, whose CHECK would otherwise share this one's name.
    override_class: Mapped[SchemeTaxClass | None] = mapped_column(
        Enum(
            SchemeTaxClass,
            name="override_class",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda members: [member.value for member in members],
        )
    )
    override_reason: Mapped[str | None]
    overridden_at: Mapped[datetime | None]
    classified_at: Mapped[datetime]


# A load percent to four places, as liquid funds state theirs (0.0070%).
LoadPercent = Numeric(7, 4)


class ExitLoadSchedule(Base):
    """A scheme's exit load as Kushagra typed it from the scheme document. Never seeded or
    guessed: AMFI's files do not carry exit loads.

    The tiers say what is charged on units redeemed within each holding period of their
    allotment; after the last tier there is no load.
    """

    __tablename__ = "exit_load_schedule"
    __table_args__ = (
        CheckConstraint("document_url ~ '^https?://'", name="document_url_is_web"),
        CheckConstraint("char_length(document_url) <= 1000", name="document_url_length"),
        CheckConstraint("char_length(note) <= 500", name="note_length"),
    )

    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("scheme.id", ondelete="CASCADE"), primary_key=True
    )
    # Days or calendar months, as the document states the periods. Every tier uses it.
    unit: Mapped[ExitLoadUnit]
    document_url: Mapped[str]
    # The day Kushagra entered the schedule or last checked it against the document.
    checked_on: Mapped[date]
    # Such as a free-units rule ("10% of units free each year"), shown and never computed.
    note: Mapped[str | None]
    updated_at: Mapped[datetime]


class ExitLoadTier(Base):
    """Units redeemed within `within` days or months of allotment pay `load_percent` of their
    redemption value, unless an earlier tier of the same schedule covers them.
    """

    __tablename__ = "exit_load_tier"
    __table_args__ = (
        CheckConstraint("within > 0", name="within_positive"),
        CheckConstraint("load_percent >= 0 AND load_percent < 100", name="load_in_range"),
    )

    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("exit_load_schedule.scheme_id", ondelete="CASCADE"), primary_key=True
    )
    within: Mapped[int] = mapped_column(primary_key=True)
    load_percent: Mapped[Decimal] = mapped_column(LoadPercent)
