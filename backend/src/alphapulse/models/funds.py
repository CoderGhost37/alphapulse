"""The fund explorer: AMFI's scheme-wise TER by month, and each scheme's rolling returns. And
Kushagra's goals for his mutual funds, with the goal each held scheme serves."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Money
from alphapulse.models.enums import FundBucket

# A TER or one of its parts, in percent a year. AMFI states them to 4 places.
TerPercent = Annotated[Decimal, mapped_column(Numeric(10, 6))]
# A return as a fraction, 0.125 for 12.5%, kept to 12 places.
Ratio = Annotated[Decimal, mapped_column(Numeric(24, 12))]


class AmfiTerFile(Base):
    """One fetch of AMFI's TER workbook for one month, with what it held and what it changed."""

    __tablename__ = "amfi_ter_file"
    __table_args__ = (
        CheckConstraint("extract(day FROM month) = 1", name="month_is_first_day"),
        CheckConstraint(
            "data_rows >= 0 AND lines >= 0 AND matched_lines >= 0 AND unmatched_lines >= 0",
            name="counts_not_negative",
        ),
        CheckConstraint("matched_lines + unmatched_lines = lines", name="lines_add_up"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_run_id: Mapped[int] = mapped_column(ForeignKey("job_run.id"))
    # The first day of the month the file covers.
    month: Mapped[date]
    fetched_at: Mapped[datetime]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    # The scheme master the lines were matched against, also kept.
    master_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    # True when fetched after the month ended, so no later TER date can arrive.
    complete: Mapped[bool]
    data_rows: Mapped[int]
    last_ter_date: Mapped[date | None]
    lines: Mapped[int]
    matched_lines: Mapped[int]
    unmatched_lines: Mapped[int]
    # Rows skipped by kind, such as {"no_scheme_code": 1}.
    problems: Mapped[dict[str, Any]]
    # {"added": n, "advanced": n, "revised": n, "unchanged": n, "older": n}
    changes: Mapped[dict[str, Any]]
    # Each unmatched line: {"nsdl_code", "name", "reason"}.
    unmatched: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class AmfiTerLine(Base):
    """A scheme as AMFI's TER file names it: its NSDL scheme code and its name.

    AMFI has put two schemes under one NSDL code (Groww, March 2026) and renames schemes under
    the same code, so a line is the pair. `name_key` is the name casefolded with every run of
    characters other than letters and digits made one space, which is how the scheme master
    file spells the same name.
    """

    __tablename__ = "amfi_ter_line"
    __table_args__ = (UniqueConstraint("nsdl_code", "name_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    nsdl_code: Mapped[str]
    name: Mapped[str]
    name_key: Mapped[str] = mapped_column(index=True)
    scheme_type: Mapped[str]
    category: Mapped[str]


class AmfiTerLink(Base):
    """A TER line matched to a stored scheme through AMFI's scheme master file. A link is never
    removed, so a scheme keeps its TER history after AMFI renames it.
    """

    __tablename__ = "amfi_ter_link"

    line_id: Mapped[int] = mapped_column(
        ForeignKey("amfi_ter_line.id", ondelete="CASCADE"), primary_key=True
    )
    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("scheme.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    linked_at: Mapped[datetime]
    master_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class AmfiTer(Base):
    """A line's TER for one month: the row of the latest TER date AMFI published in it.

    `regular_base` and `direct_base` are the Base TER before April 2026 and the Base Expense
    Ratio from then. Every other column AMFI sent is in `components` with its header.
    """

    __tablename__ = "amfi_ter"
    __table_args__ = (
        UniqueConstraint("line_id", "month"),
        CheckConstraint("extract(day FROM month) = 1", name="month_is_first_day"),
        CheckConstraint("date_trunc('month', ter_date)::date = month", name="ter_date_in_month"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("amfi_ter_line.id", ondelete="CASCADE"))
    month: Mapped[date]
    ter_date: Mapped[date]
    regular_base: Mapped[TerPercent]
    regular_total: Mapped[TerPercent]
    direct_base: Mapped[TerPercent]
    direct_total: Mapped[TerPercent]
    # [{"plan": "regular" | "direct", "label": header text, "value": decimal text}]
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class FundMetricSnapshot(Base):
    """A scheme's rolling returns over one horizon, as of its latest NAV date.

    One row per scheme and horizon: a newer as-of replaces the row, since every value can be
    worked again from the stored NAVs. `navs` and `nav_sum` fingerprint the NAVs it read, so a
    rerun recomputes only a scheme whose NAVs changed. The window returns sit in `windows` so
    the category medians can be taken without reading NAVs again.
    """

    __tablename__ = "fund_metric_snapshot"
    __table_args__ = (
        UniqueConstraint("scheme_id", "horizon_years"),
        CheckConstraint("horizon_years IN (1, 3, 5)", name="horizon_known"),
        CheckConstraint("window_count >= 0 AND navs > 0", name="counts_not_negative"),
        CheckConstraint("beats <= benchmarked AND benchmarked <= window_count", name="beats_fit"),
        CheckConstraint(
            "(median IS NULL) = (p10 IS NULL) AND (median IS NULL) = (p90 IS NULL)",
            name="percentiles_together",
        ),
        CheckConstraint("(point_return IS NULL) = (point_start IS NULL)", name="point_has_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    scheme_id: Mapped[int] = mapped_column(ForeignKey("scheme.id", ondelete="CASCADE"))
    horizon_years: Mapped[int]
    # The scheme's latest NAV date when computed.
    as_of: Mapped[date]
    computed_at: Mapped[datetime]
    navs: Mapped[int]
    nav_sum: Mapped[Decimal] = mapped_column(Numeric(30, 8))
    window_count: Mapped[int]
    # Null when there are too few windows for a distribution.
    median: Mapped[Ratio | None]
    p10: Mapped[Ratio | None]
    p90: Mapped[Ratio | None]
    # Windows with a category median to compare against, and how many beat it.
    benchmarked: Mapped[int]
    beats: Mapped[int]
    point_start: Mapped[date | None]
    point_return: Mapped[Ratio | None]
    # [{"month_end", "start", "end", "cagr", "median"}], dates ISO and decimals as text;
    # "median" is the category median for that window, or null.
    windows: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class FundGoal(Base):
    """What Kushagra set for one of the fund rule's four goals. A goal with no row, or a field
    left empty, takes the rule's default, which the screen shows as assumed.
    """

    __tablename__ = "fund_goal"
    __table_args__ = (
        CheckConstraint("horizon_years > 0 AND horizon_years <= 60", name="horizon_in_range"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(horizon_years IS NULL) = (horizon_set_on IS NULL)", name="horizon_set_on_with_horizon"
        ),
    )

    bucket: Mapped[FundBucket] = mapped_column(primary_key=True)
    # Years until the money is needed, counted from `horizon_set_on`. The emergency goal has
    # none: it is needed any day.
    horizon_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    horizon_set_on: Mapped[date | None]
    amount: Mapped[Money | None]
    updated_at: Mapped[datetime]


class FundBucketChoice(Base):
    """The goal a held scheme serves, as Kushagra picked it. Without a row the rule assumes one
    from the scheme's category.
    """

    __tablename__ = "fund_bucket_choice"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("account.id", ondelete="CASCADE"), primary_key=True
    )
    scheme_id: Mapped[int] = mapped_column(
        ForeignKey("scheme.id", ondelete="CASCADE"), primary_key=True
    )
    bucket: Mapped[FundBucket]
    updated_at: Mapped[datetime]
