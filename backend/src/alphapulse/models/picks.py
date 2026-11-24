from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Numeric, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore
from alphapulse.models.enums import SchemeChangeStatus

# Funds also hold foreign shares, so a fund's ISIN may be from any country.
ISIN_PATTERN_ANY_COUNTRY = "'^[A-Z]{2}[A-Z0-9]{9}[0-9]$'"
# Percent of a scheme's assets, summed across schemes, as the spike writes it.
WeightPct = Annotated[Decimal, mapped_column(Numeric(12, 4))]


class FundMonth(Base):
    """One month of what India's diversified equity funds hold, as ingested from one
    `fund-consensus-<month>.json` file. A corrected file for the month replaces it whole. Only
    `alphapulse.picks.ingest` writes it. The scheme counts cover diversified schemes only.
    """

    __tablename__ = "fund_month"
    __table_args__ = (
        CheckConstraint("extract(day from month) = 1", name="month_is_first_day"),
        CheckConstraint(
            "previous_month IS NULL OR previous_month < month", name="previous_is_earlier"
        ),
        CheckConstraint(
            "(previous_month IS NULL) = (schemes_compared = 0)", name="compared_when_previous"
        ),
        CheckConstraint(
            "schemes_read > 0 AND schemes_expected > 0 AND schemes_compared >= 0",
            name="counts_sane",
        ),
        CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
    )

    # The first day of the disclosed month.
    month: Mapped[date] = mapped_column(primary_key=True)
    # The month the change counts compare with.
    previous_month: Mapped[date | None]
    schemes_read: Mapped[int]
    # AMFI's count of diversified schemes, so coverage is schemes_read of schemes_expected.
    schemes_expected: Mapped[int]
    schemes_compared: Mapped[int]
    file_sha256: Mapped[str] = mapped_column(String(64))
    imported_at: Mapped[datetime]
    job_run_id: Mapped[int | None] = mapped_column(ForeignKey("job_run.id"))


class FundStock(Base):
    """One stock in one month: how much the diversified funds hold of it and how many changed
    their holding. A stock every fund sold has no holders and keeps its previous figures.
    """

    __tablename__ = "fund_stock"
    __table_args__ = (
        CheckConstraint(f"isin ~ {ISIN_PATTERN_ANY_COUNTRY}", name="isin_format"),
        CheckConstraint("schemes >= 0 AND amcs >= 0 AND amcs <= schemes", name="holders_sane"),
        CheckConstraint(
            "added >= 0 AND increased >= 0 AND reduced >= 0 AND removed >= 0",
            name="changes_not_negative",
        ),
        CheckConstraint("added + increased + reduced <= schemes", name="changes_within_holders"),
        CheckConstraint("total_weight_pct >= 0", name="weight_not_negative"),
        CheckConstraint(
            "(previous_total_weight_pct IS NULL) = (previous_schemes IS NULL)",
            name="previous_together",
        ),
    )

    month: Mapped[date] = mapped_column(
        ForeignKey("fund_month.month", ondelete="CASCADE"), primary_key=True
    )
    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str]
    industry: Mapped[str]
    foreign: Mapped[bool]
    total_weight_pct: Mapped[WeightPct]
    schemes: Mapped[int]
    amcs: Mapped[int]
    value_crore: Mapped[Crore]
    share_pct: Mapped[WeightPct]
    added: Mapped[int]
    increased: Mapped[int]
    reduced: Mapped[int]
    removed: Mapped[int]
    previous_total_weight_pct: Mapped[WeightPct | None]
    previous_schemes: Mapped[int | None]


class FundChangeMonth(Base):
    """One month of what every equity fund scheme did with each stock against the previous month,
    as ingested from one `fund-scheme-changes-<month>.json` file. A corrected file replaces it
    whole. Only `alphapulse.picks.scheme_changes` writes it. The counts cover every equity
    category, sectoral and thematic included.
    """

    __tablename__ = "fund_change_month"
    __table_args__ = (
        CheckConstraint("extract(day from month) = 1", name="month_is_first_day"),
        CheckConstraint("previous_month < month", name="previous_is_earlier"),
        CheckConstraint("schemes_expected > 0 AND schemes_compared > 0", name="counts_sane"),
        CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
    )

    # The first day of the disclosed month.
    month: Mapped[date] = mapped_column(primary_key=True)
    previous_month: Mapped[date]
    # AMFI's count of equity schemes.
    schemes_expected: Mapped[int]
    # Schemes read in both months, counted from the file's schemes.
    schemes_compared: Mapped[int]
    # Fund houses with an equity scheme in AMFI's list and none compared.
    amcs_not_compared: Mapped[list[str]] = mapped_column(ARRAY(String))
    file_sha256: Mapped[str] = mapped_column(String(64))
    imported_at: Mapped[datetime]
    job_run_id: Mapped[int | None] = mapped_column(ForeignKey("job_run.id"))


class FundChangeStock(Base):
    """A stock some compared scheme held in either month, as the change file names it."""

    __tablename__ = "fund_change_stock"
    __table_args__ = (CheckConstraint(f"isin ~ {ISIN_PATTERN_ANY_COUNTRY}", name="isin_format"),)

    month: Mapped[date] = mapped_column(
        ForeignKey("fund_change_month.month", ondelete="CASCADE"), primary_key=True
    )
    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str]
    industry: Mapped[str]
    foreign: Mapped[bool]


class FundSchemeChange(Base):
    """What one scheme did with one stock in a month, with its weight in both months. A missing
    row means only that the scheme was not compared that month.
    """

    __tablename__ = "fund_scheme_change"
    __table_args__ = (
        ForeignKeyConstraint(
            ["month", "isin"],
            ["fund_change_stock.month", "fund_change_stock.isin"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "(previous_weight_pct IS NULL) = (status = 'added')",
            name="previous_weight_unless_added",
        ),
        CheckConstraint(
            "(weight_pct IS NULL) = (status = 'removed')", name="weight_unless_removed"
        ),
        CheckConstraint(
            "shares_change_pct IS NULL OR status NOT IN ('added', 'removed')",
            name="share_change_only_when_held_both_months",
        ),
        CheckConstraint(
            "previous_weight_pct >= 0 AND weight_pct >= 0", name="weights_not_negative"
        ),
    )

    month: Mapped[date] = mapped_column(
        ForeignKey("fund_change_month.month", ondelete="CASCADE"), primary_key=True
    )
    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    # The SEBI category as the build names it, and AMFI's scheme name.
    category: Mapped[str] = mapped_column(primary_key=True)
    scheme: Mapped[str] = mapped_column(primary_key=True)
    amc: Mapped[str]
    # Outside the sectoral and thematic category.
    diversified: Mapped[bool]
    status: Mapped[SchemeChangeStatus]
    previous_weight_pct: Mapped[WeightPct | None]
    weight_pct: Mapped[WeightPct | None]
    # The split-adjusted change in share count. None when either month gives no share count.
    shares_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(16, 4))
