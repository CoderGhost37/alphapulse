from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore, Price
from alphapulse.models.enums import (
    CandidateState,
    FundamentalLine,
    Holder,
    PeriodKind,
    PerShareLine,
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
