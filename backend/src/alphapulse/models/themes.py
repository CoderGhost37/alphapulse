from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import (
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
    ThemeStatus,
)


class Theme(Base):
    """One macro driver with a direction, entered and kept by Kushagra. Every change is in
    `audit_log`. A theme always has at least one piece of evidence.
    """

    __tablename__ = "theme"
    __table_args__ = (
        CheckConstraint("title <> '' AND title = btrim(title)", name="title_trimmed"),
        CheckConstraint("strength BETWEEN -2 AND 2", name="strength_in_range"),
        # One theme per title in any case. Postgres folds the case, so Python cannot disagree.
        Index("ix_theme_title_folded", text("lower(title)"), unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    geography: Mapped[ThemeGeography]
    driver: Mapped[ThemeDriver]
    direction: Mapped[ThemeDirection]
    horizon: Mapped[ThemeHorizon]
    stage: Mapped[ThemeStage]
    # As Kushagra set it at the last review. A lapsed review halves it when read.
    strength: Mapped[int]
    # The IST day by which newer evidence or data should have confirmed the theme.
    review_by: Mapped[date]
    status: Mapped[ThemeStatus]
    created_at: Mapped[datetime]
    reviewed_at: Mapped[datetime]


class ThemeEvidence(Base):
    """A quote that passed the quote check on one stored page when it was added. The span is
    where the policy found it in that page's text, which never changes.
    """

    __tablename__ = "theme_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["parse_id", "page_number"], ["document_page.parse_id", "document_page.page_number"]
        ),
        UniqueConstraint(
            "theme_id",
            "parse_id",
            "page_number",
            "match_start",
            "match_end",
            name="uq_theme_evidence_theme_id_place",
        ),
        CheckConstraint("quote <> ''", name="quote_not_empty"),
        CheckConstraint("policy <> ''", name="policy_named"),
        CheckConstraint("match_start >= 0 AND match_end > match_start", name="span_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    theme_id: Mapped[int] = mapped_column(ForeignKey("theme.id"))
    parse_id: Mapped[int]
    page_number: Mapped[int]
    # As Kushagra typed it.
    quote: Mapped[str] = mapped_column(String(2000))
    # The quote-check policy that found it, such as quote-check/1.
    policy: Mapped[str] = mapped_column(String(40))
    match_start: Mapped[int]
    match_end: Mapped[int]
    added_at: Mapped[datetime]


class ThemeSectorExposure(Base):
    """How a theme moves one sector, from -2 to +2, and Kushagra's reason. No row means no
    exposure. Changes are in `audit_log`.
    """

    __tablename__ = "theme_sector_exposure"
    __table_args__ = (
        CheckConstraint("exposure BETWEEN -2 AND 2 AND exposure <> 0", name="exposure_in_range"),
        CheckConstraint("reason <> '' AND reason = btrim(reason)", name="reason_trimmed"),
    )

    theme_id: Mapped[int] = mapped_column(ForeignKey("theme.id"), primary_key=True)
    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"), primary_key=True)
    exposure: Mapped[int]
    reason: Mapped[str] = mapped_column(String(300))
    updated_at: Mapped[datetime]
