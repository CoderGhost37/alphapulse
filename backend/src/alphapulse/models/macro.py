from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, SmallInteger, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore
from alphapulse.models.enums import FlowParticipant, MacroFrequency, Source


class MacroSeries(Base):
    """One official macro series, such as India's real GDP growth from the World Bank."""

    __tablename__ = "macro_series"
    __table_args__ = (
        UniqueConstraint("source", "code", name="uq_macro_series_source_code"),
        CheckConstraint("year_start_month BETWEEN 1 AND 12", name="year_start_month_is_a_month"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[Source]
    # The source's own key, such as `NY.GDP.MKTP.KD.ZG:IND`, so a refetch finds the same row.
    code: Mapped[str]
    name: Mapped[str]
    unit: Mapped[str]
    frequency: Mapped[MacroFrequency]
    # The month the series' years start in: 1 for calendar years, 4 for India's financial year.
    # Annual periods start in it. Quarters start in it or every third month after. Years that
    # start after January are named by the two calendar years they span, such as FY 2025-26.
    year_start_month: Mapped[int] = mapped_column(SmallInteger, server_default="1")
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


class MacroPublication(Base):
    """The date a source file says it was published, such as the Pink Sheet's "Updated on".

    A fact about the file's bytes, so it never changes. The date has no time or zone. It is not
    when AlphaPulse fetched the file, and not when any one value in it was first released.
    """

    __tablename__ = "macro_publication"

    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"), primary_key=True)
    published_on: Mapped[date]


class MacroSeriesEdition(Base):
    """What a series' source file says about it, from when AlphaPulse captured that file.

    A run adds a row only when the series' latest edition came from another file. So the
    edition read for a past moment is the one AlphaPulse had then, even when an older file
    comes back after a newer one.
    """

    __tablename__ = "macro_series_edition"

    series_id: Mapped[int] = mapped_column(ForeignKey("macro_series.id"), primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("macro_publication.raw_artifact_id"))
    # The file's own text, with its benchmark changes and estimated months.
    definition: Mapped[str]
    # The credit line the publisher's terms ask for.
    attribution: Mapped[str]


class MarketFlow(Base):
    """What FIIs or DIIs bought and sold in one segment on one session, in crore, as known from
    `known_from`. The segment is Upstox's `data_type`, such as `NSE_EQ|CASH`.

    Kept by the rule of `MacroObservation`: a revised figure adds a row, an unchanged one adds
    nothing.
    """

    __tablename__ = "market_flow"
    __table_args__ = (
        CheckConstraint("buy >= 0 AND sell >= 0", name="amounts_not_negative"),
        CheckConstraint("net = buy - sell", name="net_is_buy_less_sell"),
    )

    day: Mapped[date] = mapped_column(primary_key=True)
    participant: Mapped[FlowParticipant] = mapped_column(primary_key=True)
    segment: Mapped[str] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    buy: Mapped[Crore]
    sell: Mapped[Crore]
    net: Mapped[Crore]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
