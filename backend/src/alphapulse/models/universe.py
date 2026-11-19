from datetime import date, datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from alphapulse.db import Base, Crore
from alphapulse.models.enums import CapCategory, SectorBasis


class Sector(Base):
    """One of the research funnel's sectors. `alphapulse.universe.sectors` is the list."""

    __tablename__ = "sector"

    code: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    # NSE's industry it comes from. Financial Services feeds four sectors.
    nse_industry: Mapped[str]
    sort_order: Mapped[int]


class SectorActivitySeries(Base):
    """The official series Kushagra chose to measure a sector's real activity, and why. One per
    sector; no row means the sector skips the activity factor. Changes are in `audit_log`.
    """

    __tablename__ = "sector_activity_series"
    __table_args__ = (
        CheckConstraint("reason <> '' AND reason = btrim(reason)", name="reason_trimmed"),
    )

    sector_code: Mapped[str] = mapped_column(ForeignKey("sector.code"), primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("macro_series.id"))
    reason: Mapped[str] = mapped_column(String(300))
    updated_at: Mapped[datetime]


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


class CapList(Base):
    """One AMFI market-cap list, identified by its file's content. Never changed: a corrected
    file is another list.
    """

    __tablename__ = "cap_list"
    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_is_lowercase_hex"),
        CheckConstraint(
            "extract(month FROM period_end) = 6 AND extract(day FROM period_end) = 30 "
            "OR extract(month FROM period_end) = 12 AND extract(day FROM period_end) = 31",
            name="period_ends_a_half_year",
        ),
        CheckConstraint("entries > 0", name="has_entries"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Of the file's bytes, the same as its raw artifacts'.
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    # The last day of the six months the averages cover, from the file's title.
    period_end: Mapped[date]
    entries: Mapped[int]


class CapListEntry(Base):
    """One company on a list, as AMFI published it. Every ISIN is kept, REIT units and
    companies outside any index included, and joined to instruments only when read.
    """

    __tablename__ = "cap_list_entry"
    __table_args__ = (
        UniqueConstraint("list_id", "rank", name="uq_cap_list_entry_list_id_rank"),
        CheckConstraint("isin ~ '^IN[A-Z0-9]{9}[0-9]$'", name="isin_is_indian"),
        CheckConstraint("rank > 0", name="rank_positive"),
        CheckConstraint("average_crore > 0", name="average_positive"),
    )

    list_id: Mapped[int] = mapped_column(ForeignKey("cap_list.id"), primary_key=True)
    isin: Mapped[str] = mapped_column(String(12), primary_key=True)
    rank: Mapped[int]
    company_name: Mapped[str]
    category: Mapped[CapCategory]
    # Column J, the average across exchanges for the six months, exactly as the file has it.
    average_crore: Mapped[Crore]


class CapListCapture(Base):
    """One upload of a list's file, unless that file was already its period's latest capture.

    The list in use at a moment comes from these rows. `raw_artifact.fetched_at` is not a
    capture time: the raw store keeps the first time identical bytes arrived.
    """

    __tablename__ = "cap_list_capture"

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("cap_list.id"))
    # The file this upload stored. Its sha256 is the list's.
    raw_artifact_id: Mapped[int] = mapped_column(ForeignKey("raw_artifact.id"))
    captured_at: Mapped[datetime]
