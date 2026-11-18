from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Usd
from alphapulse.models.enums import (
    ExtractionOutcome,
    ExtractionStatus,
    ProposalStatus,
    ThemeDirection,
    ThemeDriver,
    ThemeGeography,
    ThemeHorizon,
    ThemeStage,
)


class ExtractionRun(Base):
    """One attempt to have OpenAI propose themes from one parse of a document. A failed attempt
    is kept with what it cost, and a retry is a new row. Only `extraction.runs` writes these.
    """

    __tablename__ = "extraction_run"
    __table_args__ = (
        # One live or finished attempt per parse, prompt and model. Failed ones stay as history.
        Index(
            "ix_extraction_run_live",
            "parse_id",
            "prompt_version",
            "model",
            unique=True,
            postgresql_where=text("status <> 'failed'"),
        ),
        CheckConstraint(
            "(outcome IS NULL) = (status IN ('queued', 'sending'))", name="outcome_when_ended"
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (status IN ('queued', 'sending'))", name="finished_when_ended"
        ),
        CheckConstraint(
            "status <> 'done' OR outcome IN ('proposals', 'empty')", name="done_has_an_answer"
        ),
        CheckConstraint(
            "(sent_at IS NULL) = (reserved_usd IS NULL)", name="sent_runs_hold_a_reservation"
        ),
        CheckConstraint("status <> 'sending' OR sent_at IS NOT NULL", name="sending_was_sent"),
        CheckConstraint("status <> 'queued' OR sent_at IS NULL", name="queued_was_not_sent"),
        CheckConstraint(
            "outcome NOT IN ('over_cap', 'not_sendable', 'too_long') OR sent_at IS NULL",
            name="refused_runs_were_not_sent",
        ),
        CheckConstraint("cost_usd IS NULL OR sent_at IS NOT NULL", name="cost_only_when_sent"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("source_document.id"))
    parse_id: Mapped[int] = mapped_column(ForeignKey("document_parse.id"))
    prompt_version: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(60))
    status: Mapped[ExtractionStatus]
    outcome: Mapped[ExtractionOutcome | None]
    requested_at: Mapped[datetime]
    # Written and committed before the request goes out.
    sent_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    # The counted input. Output comes from the answer's usage.
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    # The most the request could cost. It counts against the cap until a cost replaces it.
    reserved_usd: Mapped[Usd | None]
    # From the answer's usage at published rates. Null when no usage came back.
    cost_usd: Mapped[Usd | None]
    # The answer's body exactly as received.
    response_text: Mapped[str | None]
    detail: Mapped[str | None] = mapped_column(String(500))


class ExtractionProposal(Base):
    """One theme the model proposed, as it proposed it. Kushagra accepts it into a theme, or
    rejects it. One whose quotes fail the check is auto-rejected with the reasons kept.
    """

    __tablename__ = "extraction_proposal"
    __table_args__ = (
        CheckConstraint("title <> ''", name="title_not_empty"),
        CheckConstraint(
            "(status = 'auto_rejected') = (reasons IS NOT NULL)", name="reasons_when_auto_rejected"
        ),
        CheckConstraint(
            "(status IN ('accepted', 'added_to_theme')) = (theme_id IS NOT NULL)",
            name="taken_names_a_theme",
        ),
        CheckConstraint(
            "(decided_at IS NULL) = (status IN ('awaiting_review', 'auto_rejected'))",
            name="decided_when_reviewed",
        ),
        Index("ix_extraction_proposal_run_ordinal", "run_id", "ordinal", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("extraction_run.id"))
    # The proposal's place in the model's answer, from 0.
    ordinal: Mapped[int]
    title: Mapped[str]
    geography: Mapped[ThemeGeography]
    driver: Mapped[ThemeDriver]
    direction: Mapped[ThemeDirection]
    horizon: Mapped[ThemeHorizon]
    stage: Mapped[ThemeStage]
    status: Mapped[ProposalStatus]
    # Why it was auto-rejected, one reason a line.
    reasons: Mapped[str | None]
    # The theme it became, or the existing theme it was added to.
    theme_id: Mapped[int | None] = mapped_column(ForeignKey("theme.id"))
    decided_at: Mapped[datetime | None]


class ExtractionQuote(Base):
    """One quote a proposal cites, as the model wrote it, and what the quote check found."""

    __tablename__ = "extraction_quote"
    __table_args__ = (
        CheckConstraint(
            "(result = 'found') = (match_start IS NOT NULL AND match_end IS NOT NULL)",
            name="span_when_found",
        ),
        CheckConstraint("match_start IS NULL OR match_end > match_start", name="span_valid"),
    )

    proposal_id: Mapped[int] = mapped_column(ForeignKey("extraction_proposal.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    page_number: Mapped[int]
    quote: Mapped[str]
    # `found`, a quote-check reason, or a rule of this extractor such as `duplicate_evidence`.
    result: Mapped[str] = mapped_column(String(40))
    match_start: Mapped[int | None]
    match_end: Mapped[int | None]


class ExtractionSector(Base):
    """A sector the model says the proposed theme moves, with its sign and reason."""

    __tablename__ = "extraction_sector"

    proposal_id: Mapped[int] = mapped_column(ForeignKey("extraction_proposal.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    sector_code: Mapped[str] = mapped_column(String(40))
    positive: Mapped[bool]
    reason: Mapped[str]
