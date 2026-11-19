from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Price
from alphapulse.models.enums import Timeframe


class PriceBar(Base):
    """An OHLC bar. A daily bar starts at IST midnight of its session date, as Upstox sends it."""

    __tablename__ = "price_bar"
    __table_args__ = (
        CheckConstraint("low > 0", name="low_positive"),
        CheckConstraint("low <= least(open, close) AND high >= greatest(open, close)", name="ohlc"),
        CheckConstraint("volume >= 0", name="volume_not_negative"),
        CheckConstraint(
            "timeframe <> 'day' OR (starts_at AT TIME ZONE 'Asia/Kolkata')::time = '00:00'",
            name="daily_bar_at_ist_midnight",
        ),
    )

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    timeframe: Mapped[Timeframe] = mapped_column(primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(primary_key=True)
    open: Mapped[Price]
    high: Mapped[Price]
    low: Mapped[Price]
    close: Mapped[Price]
    volume: Mapped[int] = mapped_column(BigInteger)
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))


class IndexBar(Base):
    """A daily OHLC bar of an index on its session date. Indices have no ISIN and are not
    instruments, so a bar is keyed by the index code, such as `NIFTY 500`. Upstox sends an
    index's volume as 0 or null, kept as 0.
    """

    __tablename__ = "index_bar"
    __table_args__ = (
        CheckConstraint("low > 0", name="low_positive"),
        CheckConstraint("low <= least(open, close) AND high >= greatest(open, close)", name="ohlc"),
        CheckConstraint("volume >= 0", name="volume_not_negative"),
    )

    index_code: Mapped[str] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    open: Mapped[Price]
    high: Mapped[Price]
    low: Mapped[Price]
    close: Mapped[Price]
    volume: Mapped[int] = mapped_column(BigInteger)
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))


class NavSnapshot(Base):
    """A scheme's NAV for one date. The key leads with the scheme, so the latest NAV per
    scheme is a backward scan of the primary key.

    AMFI's zero NAVs mean "no NAV" and are not stored.
    """

    __tablename__ = "nav_snapshot"
    __table_args__ = (CheckConstraint("nav > 0", name="nav_positive"),)

    scheme_id: Mapped[int] = mapped_column(ForeignKey("scheme.id"), primary_key=True)
    nav_date: Mapped[date] = mapped_column(primary_key=True)
    nav: Mapped[Price]
    raw_artifact_id: Mapped[int | None] = mapped_column(ForeignKey("raw_artifact.id"))
