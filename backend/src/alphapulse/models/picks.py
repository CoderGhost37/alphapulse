from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore, Money, Price, Quantity
from alphapulse.models.enums import (
    PlanAction,
    PlanHoldWhy,
    PlanSizing,
    PlanTaxRefusal,
    SchemeChangeStatus,
)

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

    month: Mapped[date] = mapped_column(primary_key=True)
    previous_month: Mapped[date]
    schemes_expected: Mapped[int]
    schemes_compared: Mapped[int]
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
    category: Mapped[str] = mapped_column(primary_key=True)
    scheme: Mapped[str] = mapped_column(primary_key=True)
    amc: Mapped[str]
    diversified: Mapped[bool]
    status: Mapped[SchemeChangeStatus]
    previous_weight_pct: Mapped[WeightPct | None]
    weight_pct: Mapped[WeightPct | None]
    # The split-adjusted change in share count. None when either month gives no share count.
    shares_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(16, 4))


class PicksPlan(Base):
    """The fund picks actions for his Groww holdings as `picks.method` gave them on the day it
    was built, with the tax of its sales, kept whole so a later sale or price never resizes a
    step. The newest plan for the current month is the current one. Only
    `alphapulse.picks.plan_store` writes it, and a plan is never rewritten: a new one replaces it.
    """

    __tablename__ = "picks_plan"
    __table_args__ = (
        CheckConstraint("extract(day from month) = 1", name="month_is_first_day"),
        CheckConstraint("file_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
        CheckConstraint(
            "budget = stock_value - kept_value + cash", name="budget_is_stock_less_kept_plus_cash"
        ),
        CheckConstraint("cash >= 0", name="cash_not_negative"),
        CheckConstraint("tax_unestimated >= 0", name="unestimated_not_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # The fund month whose list it follows, and that list's figures as the plan was built.
    month: Mapped[date]
    file_sha256: Mapped[str] = mapped_column(String(64))
    previous_month: Mapped[date | None]
    schemes_read: Mapped[int]
    schemes_expected: Mapped[int]
    schemes_compared: Mapped[int]
    # `picks.plan.RULE` when it was built.
    rule: Mapped[str] = mapped_column(String(64))
    built_at: Mapped[datetime]
    # The IST date of the Groww sync it was built from.
    holdings_as_of: Mapped[date]
    stock_value: Mapped[Money]
    kept_value: Mapped[Money]
    # Money he said was waiting in Groww, counted in the budget. Groww's cash cannot be read.
    cash: Mapped[Money] = mapped_column(server_default="0")
    # He stated the cash in a rebuild, zero included. False on a plan the job built, which
    # counts his stocks only.
    cash_stated: Mapped[bool] = mapped_column(server_default="false")
    budget: Mapped[Money]
    # The estimated tax of the sales that could be estimated. None when the year's tax is not
    # known; `tax_refused` says why.
    tax_total: Mapped[Money | None]
    tax_unestimated: Mapped[int]
    tax_refused: Mapped[str | None]
    exemption_used: Mapped[Money | None]
    # The newest trade on file in the Groww account.
    trades_through: Mapped[date | None]
    tax_note: Mapped[str | None]


class PicksPlanLine(Base):
    """One action of a plan, holds and keeps included, with the figures it was sized on."""

    __tablename__ = "picks_plan_line"
    __table_args__ = (
        UniqueConstraint("plan_id", "isin"),
        CheckConstraint("position >= 0", name="position_not_negative"),
        CheckConstraint("(sizing IS NOT NULL) = (action = 'buy')", name="sizing_only_for_buy"),
        CheckConstraint(
            "(hold_why IS NOT NULL) = (action = 'hold')", name="hold_why_only_for_hold"
        ),
        CheckConstraint(
            "placed_at IS NULL OR (action IN ('sell', 'trim', 'add') OR sizing = 'shares')",
            name="placed_only_for_a_sized_step",
        ),
        CheckConstraint("rank IS NOT NULL OR action = 'sell'", name="standing_unless_sell"),
        CheckConstraint(
            "(tax_refused IS NULL) = (tax_refused_kind IS NULL)", name="refusal_with_its_kind"
        ),
    )

    plan_id: Mapped[int] = mapped_column(
        ForeignKey("picks_plan.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(primary_key=True)
    isin: Mapped[str] = mapped_column(String(12))
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instrument.id"))
    name: Mapped[str]
    symbol: Mapped[str | None]
    action: Mapped[PlanAction]
    sizing: Mapped[PlanSizing | None]
    shares: Mapped[Quantity | None]
    # The close the step was sized on, and its day.
    price: Mapped[Price | None]
    price_day: Mapped[date | None]
    amount: Mapped[Money | None]
    target_value: Mapped[Money | None]
    # Groww's quantity before the step, and what it should be after.
    held_quantity: Mapped[Quantity | None]
    expected_quantity: Mapped[Quantity | None]
    average_price: Mapped[Price | None]
    current_weight_pct: Mapped[WeightPct | None]
    target_weight_pct: Mapped[WeightPct | None]
    uncapped_weight_pct: Mapped[WeightPct | None]
    hold_why: Mapped[PlanHoldWhy | None]
    # The stock's standing in the list the plan was built from. None for a sale of a stock no
    # fund holds.
    rank: Mapped[int | None]
    previous_rank: Mapped[int | None]
    total_weight_pct: Mapped[WeightPct | None]
    schemes: Mapped[int | None]
    amcs: Mapped[int | None]
    share_pct: Mapped[WeightPct | None]
    added: Mapped[int | None]
    increased: Mapped[int | None]
    reduced: Mapped[int | None]
    removed: Mapped[int | None]
    industry: Mapped[str | None]
    short_gain: Mapped[Money | None]
    long_gain: Mapped[Money | None]
    # Why the sale's tax is not estimated, and which kind of reason it is.
    tax_refused: Mapped[str | None]
    tax_refused_kind: Mapped[PlanTaxRefusal | None]
    long_term_on: Mapped[date | None]
    long_term_shares: Mapped[Quantity | None]
    wait_saves: Mapped[Money | None]
    charges: Mapped[Money | None]
    # When he ticked the step as placed in Groww: a note for him, sent nowhere.
    placed_at: Mapped[datetime | None]
