from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import Factor, FactorRunStatus, ScaleRule, ValueStatus, ZKind

Stat = Annotated[Decimal, mapped_column(Numeric(30, 12))]
ZValue = Annotated[Decimal, mapped_column(Numeric(6, 4))]
Weight = Annotated[Decimal, mapped_column(Numeric(4, 2))]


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
    """One sector's composite in a run: exactly the sum of its stored contributions."""

    __tablename__ = "sector_score"
    __table_args__ = (
        CheckConstraint("(composite IS NULL) = (weight_used = 0)", name="composite_when_weighted"),
        CheckConstraint("weight_used >= 0", name="weight_used_not_negative"),
        CheckConstraint("factors_used >= 0", name="factors_used_not_negative"),
    )

    run_id: Mapped[int] = mapped_column(ForeignKey("research_run.id"), primary_key=True)
    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"), primary_key=True)
    composite: Mapped[ZValue | None]
    weight_used: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    factors_used: Mapped[int]
