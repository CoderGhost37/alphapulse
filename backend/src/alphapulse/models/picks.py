from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore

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
