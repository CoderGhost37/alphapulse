from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    false,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import (
    Factor,
    FactorRunStatus,
    ScaleRule,
    SectorStage,
    ValueStatus,
    ZKind,
)

Stat = Annotated[Decimal, mapped_column(Numeric(30, 12))]
ZValue = Annotated[Decimal, mapped_column(Numeric(6, 4))]
Weight = Annotated[Decimal, mapped_column(Numeric(4, 2))]
RsValue = Annotated[Decimal, mapped_column(Numeric(10, 4))]


class ResearchRun(Base):
    """One dated snapshot of sector scoring, never changed once written. A past run is read
    only from its own rows, so editing a theme or a series later does not change it. Only
    `alphapulse.scoring.runs` writes the four research run tables.
    """

    __tablename__ = "research_run"
    __table_args__ = (
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_hex"),
        CheckConstraint("method <> ''", name="method_named"),
        Index("ix_research_run_taken_at", "taken_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    taken_at: Mapped[datetime]
    job_run_id: Mapped[int | None] = mapped_column(ForeignKey("job_run.id"))
    method: Mapped[str] = mapped_column(String(40))
    # The hash of the method, weights and readings. Not unique: a run can return to an
    # earlier state.
    fingerprint: Mapped[str] = mapped_column(String(64))


class ResearchRunFactor(Base):
    __tablename__ = "research_run_factor"
    __table_args__ = (
        CheckConstraint("weight >= 0 AND weight <= 10", name="weight_in_range"),
        CheckConstraint("(scale_rule IS NOT NULL) = (status = 'scored')", name="rule_when_scored"),
        CheckConstraint("values_count >= 0", name="values_count_not_negative"),
        CheckConstraint("status <> 'not_built' OR values_count = 0", name="unbuilt_has_no_values"),
    )

    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"), primary_key=True)
    factor: Mapped[Factor] = mapped_column(primary_key=True)
    weight: Mapped[Weight]
    status: Mapped[FactorRunStatus]
    z_kind: Mapped[ZKind]
    scale_rule: Mapped[ScaleRule | None]
    values_count: Mapped[int]


class SectorFactorValue(Base):
    """One sector's value of one built factor in a run. A scored row explains its Z alone: it
    is (raw - center) / scale clipped at ±3 and rounded to 4 places.
    """

    __tablename__ = "sector_factor_value"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "factor"], ["research_run_factor.run_id", "research_run_factor.factor"]
        ),
        CheckConstraint("(raw IS NULL) = (status = 'missing')", name="raw_unless_missing"),
        CheckConstraint(
            "num_nulls(center, scale, z, contribution) "
            "= CASE WHEN status = 'scored' THEN 0 ELSE 4 END",
            name="terms_when_scored",
        ),
        CheckConstraint("scale > 0", name="scale_positive"),
        CheckConstraint("z BETWEEN -3 AND 3", name="z_clipped"),
        CheckConstraint("status = 'scored' OR detail IS NOT NULL", name="unscored_says_why"),
    )

    run_id: Mapped[int] = mapped_column(primary_key=True)
    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"), primary_key=True)
    factor: Mapped[Factor] = mapped_column(primary_key=True)
    status: Mapped[ValueStatus]
    detail: Mapped[str | None]
    raw: Mapped[Stat | None]
    center: Mapped[Stat | None]
    scale: Mapped[Stat | None]
    z: Mapped[ZValue | None]
    contribution: Mapped[ZValue | None]
    inputs: Mapped[dict[str, Any]]


class SectorScore(Base):
    """One sector's composite in a run, exactly the sum of its stored contributions, and its
    stage as of the week ending on `stage_week`, the latest Friday on or before the run's IST
    date. A stage explains itself from its row: momentum is the RS trend less the RS trend 4
    weeks before, and the stage follows from those and `weeks_above` by
    `alphapulse.scoring.stage.classify`. Runs taken before the stage was built have no week.
    """

    __tablename__ = "sector_score"
    __table_args__ = (
        CheckConstraint("(composite IS NULL) = (weight_used = 0)", name="composite_when_weighted"),
        CheckConstraint("weight_used >= 0", name="weight_used_not_negative"),
        CheckConstraint("factors_used >= 0", name="factors_used_not_negative"),
        CheckConstraint("(stage IS NULL) = (stage_detail IS NOT NULL)", name="stage_or_why_not"),
        CheckConstraint("stage IS NULL OR stage_week IS NOT NULL", name="week_when_staged"),
        CheckConstraint(
            "num_nulls(rs_trend, rs_trend_before, rs_momentum, weeks_above) "
            "= CASE WHEN stage IS NULL THEN 4 ELSE 0 END",
            name="rs_when_staged",
        ),
        CheckConstraint("rs_momentum = rs_trend - rs_trend_before", name="momentum_is_change"),
        CheckConstraint("weeks_above BETWEEN 0 AND 52", name="weeks_above_in_range"),
        CheckConstraint(
            "NOT early OR stage IN ('starting', 'just_started')", name="early_only_when_starting"
        ),
    )

    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"), primary_key=True)
    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"), primary_key=True)
    composite: Mapped[ZValue | None]
    weight_used: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    factors_used: Mapped[int]
    stage: Mapped[SectorStage | None]
    # Why there is no stage: too few weeks, or a run taken before the stage was built.
    stage_detail: Mapped[str | None]
    stage_week: Mapped[date | None]
    rs_trend: Mapped[RsValue | None]
    rs_trend_before: Mapped[RsValue | None]
    rs_momentum: Mapped[RsValue | None]
    weeks_above: Mapped[int | None]
    # Starting or just started, and a fundamental factor's Z above 0 in the same run.
    early: Mapped[bool] = mapped_column(server_default=false())


class SectorBacktest(Base):
    """One backtest of the sector model over past months, never changed once written. Only
    `alphapulse.scoring.backtest` writes it and its months. `settings` holds the weights,
    factors, dates and method labels it ran under, `summary` the hit rates and spreads.
    """

    __tablename__ = "sector_backtest"
    __table_args__ = (
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_hex"),
        CheckConstraint("method <> ''", name="method_named"),
        Index("ix_sector_backtest_taken_at", "taken_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    taken_at: Mapped[datetime]
    job_run_id: Mapped[int | None] = mapped_column(ForeignKey("job_run.id"))
    method: Mapped[str] = mapped_column(String(40))
    # The hash of everything stored but the moment, so an unchanged rerun writes nothing.
    fingerprint: Mapped[str] = mapped_column(String(64))
    settings: Mapped[dict[str, Any]]
    summary: Mapped[dict[str, Any]]


class SectorBacktestMonth(Base):
    """One month of a backtest: the factors its composites weighed, each sector's composite,
    rank and forward returns, and the top and bottom thirds over each window.
    """

    __tablename__ = "sector_backtest_month"

    run_id: Mapped[int] = mapped_column(ForeignKey("sector_backtest.id"), primary_key=True)
    # The month's last Nifty 500 session.
    month_end: Mapped[date] = mapped_column(primary_key=True)
    factors: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    sectors: Mapped[dict[str, Any]]
    windows: Mapped[dict[str, Any]]
