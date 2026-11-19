from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore
from alphapulse.models.enums import IncomeLine, PeriodKind, StatementBasis


class FundamentalSnapshot(Base):
    """One income statement line of a company for one period, as known from `known_from`.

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
    basis: Mapped[StatementBasis] = mapped_column(primary_key=True)
    period_kind: Mapped[PeriodKind] = mapped_column(primary_key=True)
    period_month: Mapped[date] = mapped_column(primary_key=True)
    line: Mapped[IncomeLine] = mapped_column(primary_key=True)
    known_from: Mapped[datetime] = mapped_column(primary_key=True)
    value: Mapped[Crore]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
