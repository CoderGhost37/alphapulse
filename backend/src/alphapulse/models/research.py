from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore, Price
from alphapulse.models.enums import (
    CandidateState,
    EstimateMetric,
    FundamentalLine,
    Holder,
    ListedAction,
    NewsSource,
    PeriodKind,
    PerShareLine,
    ReportFigureKind,
    ReportRating,
    Statement,
    StatementBasis,
)

# A share of a company's equity, 0 to 100. Upstox states it with 2 places.
Percent = Annotated[Decimal, mapped_column(Numeric(7, 4))]


class FundamentalSnapshot(Base):
    """One statement line of a company for one period, in crore, as known from `known_from`.

    Upstox sends only the latest 4 quarters and 4 years, so every value is kept as first seen.
    A restated value adds a row rather than changing one, so a reader can ask what was known at
    any moment; an unchanged value adds nothing. A period is stored as the first day of the
    month it ends in, so `Sep 2026` is 1 Sep 2026.
    """

    __tablename__ = "fundamental_snapshot"
    __table_args__ = (
        CheckConstraint("extract(day FROM period_month) = 1", name="period_month_on_first"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    statement: Mapped[Statement] = mapped_column(primary_key=True)
    basis: Mapped[StatementBasis] = mapped_column(primary_key=True)
    period_kind: Mapped[PeriodKind] = mapped_column(primary_key=True)
    period_month: Mapped[date] = mapped_column(primary_key=True)
    line: Mapped[FundamentalLine] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    value: Mapped[Crore]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class PerShareSnapshot(Base):
    """One per-share line of a company's yearly income statement, in rupees, as known from
    `known_from`, kept by the same rule as `FundamentalSnapshot`.
    """

    __tablename__ = "per_share_snapshot"
    __table_args__ = (
        CheckConstraint("extract(day FROM period_month) = 1", name="period_month_on_first"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    basis: Mapped[StatementBasis] = mapped_column(primary_key=True)
    period_month: Mapped[date] = mapped_column(primary_key=True)
    line: Mapped[PerShareLine] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    rupees: Mapped[Price]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class ShareholdingSnapshot(Base):
    """The percentage of a company's shares one holder category held in a filed shareholding
    pattern, as known from `known_from`, kept by the same rule as `FundamentalSnapshot`. Upstox
    sends the latest 4 patterns and no pledge figure. Most are quarter ends; a pattern filed
    after an event, such as an allotment, has its own month (51 members on 20 Nov 2026).
    """

    __tablename__ = "shareholding_snapshot"
    __table_args__ = (
        CheckConstraint("extract(day FROM period_month) = 1", name="period_month_on_first"),
        CheckConstraint("percent BETWEEN 0 AND 100", name="percent_in_range"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    period_month: Mapped[date] = mapped_column(primary_key=True)
    holder: Mapped[Holder] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    percent: Mapped[Percent]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class ListedActionSnapshot(Base):
    """A corporate action of a listed company as Upstox's feed states it, as known from
    `known_from`, kept by the same rule as `FundamentalSnapshot`.

    The feed lists only actions with an ex-date in the last 12 months, so every one is kept as
    first seen and none is removed when it leaves the feed. An action is its kind, ex-date,
    announcement date and dividend type (empty for any other kind); a changed amount, ratio,
    record date or text, such as a revised dividend, adds a row. For every `ratio_from` shares
    held, a bonus adds `ratio_to` new shares, a split leaves `ratio_to` shares in their place
    and a rights issue offers `ratio_to` new shares, as in the ledger's `CorporateAction`.
    """

    __tablename__ = "listed_action_snapshot"
    __table_args__ = (
        CheckConstraint("ratio_from > 0 AND ratio_to > 0", name="ratio_positive"),
        CheckConstraint(
            "(kind = 'dividend') = (rupees IS NOT NULL)"
            " AND (kind = 'dividend') = (ratio_from IS NULL AND ratio_to IS NULL)"
            " AND (kind = 'dividend' OR dividend_type = '')",
            name="fields_match_kind",
        ),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    kind: Mapped[ListedAction] = mapped_column(primary_key=True)
    ex_date: Mapped[date] = mapped_column(primary_key=True)
    announced_on: Mapped[date] = mapped_column(primary_key=True)
    dividend_type: Mapped[str] = mapped_column(String(40), primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    record_date: Mapped[date]
    ratio_from: Mapped[int | None]
    ratio_to: Mapped[int | None]
    # A dividend's rupees per share.
    rupees: Mapped[Price | None]
    details: Mapped[str] = mapped_column(Text)
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class ActionFile(Base):
    """A corporate actions file Kushagra downloaded from nseindia.com and uploaded, what it held
    and what it added. Upstox lists only the last 12 months of actions, so an older bonus or
    split comes from such a file.
    """

    __tablename__ = "action_file"
    __table_args__ = (
        CheckConstraint(
            "lines >= 0 AND added >= 0 AND already_stored >= 0"
            " AND listed_by_upstox >= 0 AND dividends >= 0 AND other >= 0",
            name="counts_not_negative",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255))
    uploaded_at: Mapped[datetime]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    # Data lines, header and blank lines left out.
    lines: Mapped[int]
    added: Mapped[int]
    # The same action, with the same ratio, from an earlier file.
    already_stored: Mapped[int]
    # The same action, with the same ratio, in Upstox's feed, so not stored again.
    listed_by_upstox: Mapped[int]
    dividends: Mapped[int]
    # Lines with any other purpose, such as rights, AGMs or buybacks.
    other: Mapped[int]
    # Each line not read or not matched: {"line", "symbol", "purpose", "ex_date", "reason"}.
    problems: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class FiledAction(Base):
    """A bonus or split as an uploaded file states it, matched to an instrument by symbol. For
    every `ratio_from` shares held, a bonus adds `ratio_to` new shares and a split leaves
    `ratio_to` in their place, as in `ListedActionSnapshot`. A file stating the same action with
    another ratio adds a row, so the disagreement is kept and shown.
    """

    __tablename__ = "filed_action"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "kind",
            "ex_date",
            "ratio_from",
            "ratio_to",
            name="uq_filed_action_instrument_kind_ex_date_ratio",
        ),
        CheckConstraint("ratio_from > 0 AND ratio_to > 0", name="ratio_positive"),
        CheckConstraint("kind IN ('bonus', 'split')", name="share_action"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    kind: Mapped[ListedAction]
    ex_date: Mapped[date]
    ratio_from: Mapped[int]
    ratio_to: Mapped[int]
    record_date: Mapped[date | None]
    # The purpose as the file states it.
    purpose: Mapped[str] = mapped_column(Text)
    action_file_id: Mapped[int] = mapped_column(ForeignKey("action_file.id"))
    # The line of the file, counting the header as line 1.
    line: Mapped[int]


class AuditorConcern(Base):
    """An auditor concern Kushagra set by hand on a company, with his reason. While it is set,
    the universe screen's quality gates drop the company. Every change is in `audit_log`.
    """

    __tablename__ = "auditor_concern"
    __table_args__ = (
        CheckConstraint("reason <> '' AND reason = btrim(reason)", name="reason_trimmed"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    reason: Mapped[str] = mapped_column(String(500))
    set_at: Mapped[datetime]


# The longest reject reason and thesis field, in characters after trimming.
REJECT_REASON_LENGTH = 500
THESIS_FIELD_LENGTH = 2000
THESIS_FIELDS = ("why_company", "why_now", "must_go_right", "proves_wrong", "exit_triggers")


class Candidate(Base):
    """A company Kushagra started researching, from a shortlist or anywhere in the Nifty 500
    list, and where it stands. Every change is in `audit_log`.
    """

    __tablename__ = "candidate"
    __table_args__ = (
        CheckConstraint(
            "(state = 'rejected') = (reject_reason IS NOT NULL)", name="reason_when_rejected"
        ),
        CheckConstraint(
            "reject_reason <> '' AND reject_reason = btrim(reject_reason)",
            name="reject_reason_trimmed",
        ),
        CheckConstraint("changed_at >= started_at", name="changed_after_start"),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    state: Mapped[CandidateState]
    # The research run it was started from, or null when no run existed.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("research_run.id"))
    started_at: Mapped[datetime]
    # The last change of its state, reject reason or thesis.
    changed_at: Mapped[datetime]
    reject_reason: Mapped[str | None] = mapped_column(String(REJECT_REASON_LENGTH))


class Thesis(Base):
    """A candidate's current thesis, each field trimmed and null when empty. Earlier versions
    are in `audit_log`.
    """

    __tablename__ = "thesis"
    __table_args__ = tuple(
        CheckConstraint(f"{field} <> '' AND {field} = btrim({field})", name=f"{field}_trimmed")
        for field in THESIS_FIELDS
    )

    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("candidate.instrument_id"), primary_key=True
    )
    why_company: Mapped[str | None] = mapped_column(String(THESIS_FIELD_LENGTH))
    why_now: Mapped[str | None] = mapped_column(String(THESIS_FIELD_LENGTH))
    must_go_right: Mapped[str | None] = mapped_column(String(THESIS_FIELD_LENGTH))
    proves_wrong: Mapped[str | None] = mapped_column(String(THESIS_FIELD_LENGTH))
    exit_triggers: Mapped[str | None] = mapped_column(String(THESIS_FIELD_LENGTH))
    updated_at: Mapped[datetime]


class ResearchReport(Base):
    """A broker report on one company, entered by hand from a stored source document. A sector
    note covering several companies has one report per company. Every change is in `audit_log`.
    """

    __tablename__ = "research_report"
    __table_args__ = (
        UniqueConstraint("document_id", "instrument_id"),
        CheckConstraint("broker <> '' AND broker = btrim(broker)", name="broker_trimmed"),
        CheckConstraint(
            "rating_text <> '' AND rating_text = btrim(rating_text)", name="rating_text_trimmed"
        ),
        CheckConstraint("target_price > 0", name="target_price_positive"),
        CheckConstraint(
            "horizon_months IS NULL OR (horizon_months BETWEEN 1 AND 60 "
            "AND target_price IS NOT NULL)",
            name="horizon_of_a_target",
        ),
        CheckConstraint("changed_at >= entered_at", name="changed_after_entry"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("source_document.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    broker: Mapped[str] = mapped_column(String(200))
    # The IST day the report is dated, which may differ from the document's publication day.
    report_date: Mapped[date]
    rating: Mapped[ReportRating]
    # The broker's own word, as Kushagra typed it.
    rating_text: Mapped[str] = mapped_column(String(100))
    target_price: Mapped[Price | None]
    horizon_months: Mapped[int | None] = mapped_column(SmallInteger)
    entered_at: Mapped[datetime]
    changed_at: Mapped[datetime]


class ReportFigure(Base):
    """One figure of a research report with the quote that passed the quote check on a stored
    page of the report's own document, like `theme_evidence`. The rating and target values are
    on the report; an estimate's value is here, in crore or, for EPS, in rupees.
    """

    __tablename__ = "report_figure"
    __table_args__ = (
        ForeignKeyConstraint(
            ["parse_id", "page_number"], ["document_page.parse_id", "document_page.page_number"]
        ),
        UniqueConstraint(
            "report_id",
            "kind",
            "fiscal_year",
            "metric",
            name="uq_report_figure_report_id_figure",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "(kind = 'estimate') = (fiscal_year IS NOT NULL)", name="year_of_an_estimate"
        ),
        CheckConstraint("(kind = 'estimate') = (metric IS NOT NULL)", name="metric_of_an_estimate"),
        CheckConstraint("fiscal_year BETWEEN 2000 AND 2099", name="fiscal_year_in_range"),
        CheckConstraint(
            "(rupees IS NOT NULL) = coalesce(metric = 'eps', false)", name="rupees_for_eps"
        ),
        CheckConstraint(
            "(crore IS NOT NULL) = coalesce(metric <> 'eps', false)", name="crore_for_amounts"
        ),
        CheckConstraint("quote <> ''", name="quote_not_empty"),
        CheckConstraint("policy <> ''", name="policy_named"),
        CheckConstraint("match_start >= 0 AND match_end > match_start", name="span_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("research_report.id"))
    kind: Mapped[ReportFigureKind]
    # The calendar year the fiscal year ends in: FY27 is 2027.
    fiscal_year: Mapped[int | None] = mapped_column(SmallInteger)
    metric: Mapped[EstimateMetric | None]
    crore: Mapped[Crore | None]
    rupees: Mapped[Price | None]
    parse_id: Mapped[int]
    page_number: Mapped[int]
    # As Kushagra typed it.
    quote: Mapped[str] = mapped_column(String(2000))
    # The quote-check policy that found it, such as quote-check/1.
    policy: Mapped[str] = mapped_column(String(40))
    match_start: Mapped[int]
    match_end: Mapped[int]


NEWS_HEADING_LENGTH = 500
NEWS_SUMMARY_LENGTH = 1000
NEWS_LINK_LENGTH = 2000


class NewsItem(Base):
    """One news item as its source sent it: the heading, a summary and the link, never the
    article behind the link. Kept for 90 days.
    """

    __tablename__ = "news_item"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_news_item_source_external_id"),
        CheckConstraint("external_id <> ''", name="external_id_not_empty"),
        CheckConstraint("heading <> '' AND heading = btrim(heading)", name="heading_trimmed"),
        CheckConstraint("summary <> '' AND summary = btrim(summary)", name="summary_trimmed"),
        CheckConstraint("link ~ '^https?://'", name="link_is_web"),
        Index("ix_news_item_published_at", "published_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[NewsSource]
    # The source's id for the item: an RSS guid, or the link when there is none.
    external_id: Mapped[str] = mapped_column(String(NEWS_LINK_LENGTH))
    heading: Mapped[str] = mapped_column(String(NEWS_HEADING_LENGTH))
    summary: Mapped[str | None] = mapped_column(String(NEWS_SUMMARY_LENGTH))
    link: Mapped[str] = mapped_column(String(NEWS_LINK_LENGTH))
    published_at: Mapped[datetime]
    # False when the source sends no time, as PIB's feed does: published_at is then when
    # AlphaPulse first fetched the item.
    published_sent: Mapped[bool]
    # When AlphaPulse first fetched it.
    fetched_at: Mapped[datetime]
    # The response the stored heading, summary and link were read from.
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class NewsItemInstrument(Base):
    """An instrument Upstox returned a news item for. One item can name several."""

    __tablename__ = "news_item_instrument"
    __table_args__ = (Index("ix_news_item_instrument_instrument_id", "instrument_id"),)

    news_item_id: Mapped[int] = mapped_column(
        ForeignKey("news_item.id", ondelete="CASCADE"), primary_key=True
    )
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
