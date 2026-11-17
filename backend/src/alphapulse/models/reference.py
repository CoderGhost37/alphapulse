from datetime import date, datetime

from sqlalchemy import CheckConstraint, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import AccountKind, AssetClass, MarketDayKind, SchemePlan, Source

ISIN_PATTERN = "'^IN[A-Z0-9]{10}$'"


class Instrument(Base):
    """A listed stock or ETF. Upstox and Groww data join on its ISIN."""

    __tablename__ = "instrument"
    __table_args__ = (CheckConstraint(f"isin ~ {ISIN_PATTERN}", name="isin_format"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    isin: Mapped[str] = mapped_column(unique=True)
    symbol: Mapped[str | None]
    name: Mapped[str]
    asset_class: Mapped[AssetClass]


class Scheme(Base):
    """A mutual fund scheme, one plan and option, keyed by its AMFI scheme code.

    ISINs are not unique in AMFI's file: some rows have none and a few share one across
    two codes. So they are plain nullable columns.
    """

    __tablename__ = "scheme"
    __table_args__ = (
        CheckConstraint("amfi_code > 0", name="amfi_code_positive"),
        CheckConstraint(
            f"isin_payout_or_growth ~ {ISIN_PATTERN}", name="isin_payout_or_growth_format"
        ),
        CheckConstraint(f"isin_reinvestment ~ {ISIN_PATTERN}", name="isin_reinvestment_format"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    amfi_code: Mapped[int] = mapped_column(unique=True)
    isin_payout_or_growth: Mapped[str | None]
    isin_reinvestment: Mapped[str | None]
    name: Mapped[str]
    plan: Mapped[SchemePlan | None]
    # AMFI spells options many ways (`Growth`, `GROWTH`, `Growth Option`), so keep its text.
    option: Mapped[str | None]
    amc: Mapped[str]
    # The bracketed text of AMFI's category line, such as `Debt Scheme - Liquid Fund`.
    category: Mapped[str | None]


class Account(Base):
    """A demat account or a mutual fund folio."""

    __tablename__ = "account"
    __table_args__ = (
        UniqueConstraint(
            "kind", "institution", "number", name="uq_account_kind_institution_number"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[AccountKind]
    # The broker for a demat account, the AMC for a folio.
    institution: Mapped[str]
    number: Mapped[str]


class MarketDay(Base):
    """An NSE cash-market day that departs from the regular weekday session.

    A holiday closes a weekday. A special session opens a day at its own times, such as
    Muhurat trading on a Diwali holiday or a Saturday session. Every other weekday trades
    09:15 to 15:30 IST and every other weekend day is closed.
    """

    __tablename__ = "market_day"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'special_session') = (opens_at IS NOT NULL)", name="special_session_has_times"
        ),
        CheckConstraint("(opens_at IS NULL) = (closes_at IS NULL)", name="opens_with_close"),
        CheckConstraint("closes_at > opens_at", name="closes_after_open"),
        CheckConstraint(
            "(opens_at AT TIME ZONE 'Asia/Kolkata')::date = day", name="session_on_its_day"
        ),
    )

    day: Mapped[date] = mapped_column(primary_key=True)
    kind: Mapped[MarketDayKind]
    description: Mapped[str]
    opens_at: Mapped[datetime | None]
    closes_at: Mapped[datetime | None]
    source: Mapped[Source]
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())


class MarketCalendarYear(Base):
    """A year whose full holiday list is loaded. Without a row the calendar warns."""

    __tablename__ = "market_calendar_year"
    __table_args__ = (CheckConstraint("year BETWEEN 2000 AND 2100", name="year_in_range"),)

    year: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    source: Mapped[Source]
    fetched_at: Mapped[datetime]
