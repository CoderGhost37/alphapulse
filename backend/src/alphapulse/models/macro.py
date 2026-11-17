from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import MacroFrequency, Source


class MacroSeries(Base):
    """One official macro series, such as India's real GDP growth from the World Bank."""

    __tablename__ = "macro_series"
    __table_args__ = (UniqueConstraint("source", "code", name="uq_macro_series_source_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[Source]
    # The source's own key, such as `NY.GDP.MKTP.KD.ZG:IND`, so a refetch finds the same row.
    code: Mapped[str]
    name: Mapped[str]
    unit: Mapped[str]
    frequency: Mapped[MacroFrequency]
    # ISO 3166 alpha-3, or the source's code for a region such as `WLD`.
    geography: Mapped[str]


class MacroObservation(Base):
    """A series' value for one period, as known from `known_from`.

    A revision adds a row rather than changing one, so a score computed for a past date uses
    only what had been published by then. A refetch with an unchanged value adds nothing.
    """

    __tablename__ = "macro_observation"
    __table_args__ = (
        CheckConstraint("extract(day FROM period_start) = 1", name="period_starts_on_first"),
    )

    series_id: Mapped[int] = mapped_column(ForeignKey("macro_series.id"), primary_key=True)
    period_start: Mapped[date] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    # Room for 16 integer digits (GDP in US dollars) and the 15 or so significant digits the
    # World Bank prints for a growth rate, since Postgres rounds extra digits silently.
    value: Mapped[Decimal] = mapped_column(Numeric(32, 16))
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
