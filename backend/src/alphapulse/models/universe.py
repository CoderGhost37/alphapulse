from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base
from alphapulse.models.enums import SectorBasis


class Sector(Base):
    """One of the research funnel's sectors. `alphapulse.universe.sectors` is the list."""

    __tablename__ = "sector"

    code: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    # NSE's industry it comes from. Financial Services feeds four sectors.
    nse_industry: Mapped[str]
    sort_order: Mapped[int]


class IndexImport(Base):
    """One constituent file loaded for an index, with what it changed."""

    __tablename__ = "index_import"
    __table_args__ = (
        UniqueConstraint("index_code", "as_of", name="uq_index_import_index_code_as_of"),
        CheckConstraint(
            "members > 0 AND added >= 0 AND removed >= 0 AND skipped >= 0", name="counts_valid"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    index_code: Mapped[str]
    # The date the file describes. Membership changes take effect on it.
    as_of: Mapped[date]
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    imported_at: Mapped[datetime] = mapped_column(server_default=func.now())
    members: Mapped[int]
    added: Mapped[int]
    removed: Mapped[int]
    # Placeholder rows NSE Indices adds around a corporate action, such as `Dummy HEG Ltd.`
    skipped: Mapped[int]


class IndexMembership(Base):
    """An instrument's time in an index, from the first file that lists it to the first that
    does not. Kept so a backtest can use the index as it was, not as it is now.
    """

    __tablename__ = "index_membership"
    __table_args__ = (
        CheckConstraint("valid_to > valid_from", name="ends_after_start"),
        # An instrument is in an index at most once at a time.
        Index(
            "ix_index_membership_open",
            "index_code",
            "instrument_id",
            unique=True,
            postgresql_where=text("valid_to IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    index_code: Mapped[str]
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"))
    valid_from: Mapped[date]
    # The as-of date of the first file without it. Null while it is a member.
    valid_to: Mapped[date | None]
    added_by_import_id: Mapped[int] = mapped_column(ForeignKey("index_import.id"))
    removed_by_import_id: Mapped[int | None] = mapped_column(ForeignKey("index_import.id"))


class InstrumentSector(Base):
    """The sector an instrument is studied in, and why. Changes are in `audit_log`."""

    __tablename__ = "instrument_sector"

    instrument_id: Mapped[int] = mapped_column(ForeignKey("instrument.id"), primary_key=True)
    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"))
    basis: Mapped[SectorBasis]
    # The rule or person behind the choice, in words the UI shows.
    reason: Mapped[str]
    # NSE's industry text from the latest file, kept even when the sector was set by hand.
    nse_industry: Mapped[str]
    updated_at: Mapped[datetime]
