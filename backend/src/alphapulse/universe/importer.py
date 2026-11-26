"""Loads an index constituent file: instruments, point-in-time membership and sectors."""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import (
    AuditLog,
    IndexImport,
    IndexMembership,
    Instrument,
    InstrumentSector,
    Sector,
)
from alphapulse.models.enums import AssetClass, SectorBasis, Source
from alphapulse.raw_store import RawStore
from alphapulse.universe.sectors import SECTORS, UnknownIndustryError, place

NIFTY_500 = "NIFTY 500"
HEADER = ["Company Name", "Industry", "Symbol", "Series", "ISIN Code"]
_ISIN = re.compile(r"IN[A-Z0-9]{10}")
ACTOR = "universe_import"


class ConstituentFileError(ValueError):
    """The file is not a constituent list this importer can trust."""


class OutOfOrderError(ConstituentFileError):
    """The index already has a file dated on or after this one."""


@dataclass(frozen=True)
class Constituent:
    name: str
    industry: str
    symbol: str
    isin: str


@dataclass(frozen=True)
class ImportResult:
    import_id: int
    members: int
    added: int
    removed: int
    skipped: int
    # Sector code to member count after the import.
    sectors: dict[str, int] = field(default_factory=dict)
    # Members whose sector came from a name rule and has not been set by hand.
    to_review: int = 0


@dataclass(frozen=True)
class ParsedFile:
    rows: list[Constituent]
    # Placeholder rows left out, such as `Dummy HEG Ltd.` with ISIN `DUM545A01024`.
    skipped: list[str]


def _placeholder(symbol: str, isin: str) -> bool:
    return symbol.startswith("DUMMY") and isin.startswith("DUM")


def parse_constituents(content: bytes) -> ParsedFile:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ConstituentFileError(
            f"the file is not UTF-8 text: byte {error.start} cannot be read"
        ) from None
    reader = csv.reader(io.StringIO(text))
    try:
        lines = list(reader)
    except csv.Error as error:
        raise ConstituentFileError(f"line {reader.line_num} is not valid CSV: {error}") from None
    header = lines[0] if lines else None
    if header is None or [cell.strip() for cell in header] != HEADER:
        raise ConstituentFileError(f"expected the header {','.join(HEADER)}, got {header}")
    rows: list[Constituent] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for number, cells in enumerate(lines[1:], start=2):
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(HEADER):
            raise ConstituentFileError(f"line {number} has {len(cells)} fields, not 5")
        name, industry, symbol, _series, isin = (cell.strip() for cell in cells)
        if _placeholder(symbol, isin):
            skipped.append(name)
            continue
        if not _ISIN.fullmatch(isin):
            raise ConstituentFileError(f"line {number}: {isin!r} is not an Indian ISIN")
        if isin in seen:
            raise ConstituentFileError(f"line {number}: {isin} is listed twice")
        seen.add(isin)
        rows.append(Constituent(name, industry, symbol, isin))
    if not rows:
        raise ConstituentFileError("the file lists no constituents")
    unknown = sorted({row.industry for row in rows} - _known_industries())
    if unknown:
        raise UnknownIndustryError(
            f"no sector covers NSE industry {', '.join(map(repr, unknown))}; "
            "add it to alphapulse.universe.sectors first"
        )
    return ParsedFile(rows, skipped)


def _known_industries() -> set[str]:
    return {sector.nse_industry for sector in SECTORS}


def sync_sectors(session: Session) -> None:
    """Write the sector list in `alphapulse.universe.sectors` to the `sector` table."""
    for order, sector in enumerate(SECTORS):
        values = {
            "code": sector.code,
            "name": sector.name,
            "nse_industry": sector.nse_industry,
            "sort_order": order,
        }
        statement = insert(Sector).values(**values)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[Sector.code],
                set_={
                    key: statement.excluded[key] for key in ("name", "nse_industry", "sort_order")
                },
            )
        )


def _lock_key(index_code: str) -> int:
    digest = hashlib.blake2b(f"alphapulse.index_import:{index_code}".encode(), digest_size=8)
    return int.from_bytes(digest.digest(), "big", signed=True)


# PostgreSQL limits one statement to 65,535 bind parameters; 4 per row allows up to 16,383.
_UPSERT_BATCH_SIZE = 5_000


def _upsert_instruments(
    session: Session, rows: list[Constituent], *, batch_size: int | None = None
) -> dict[str, int]:
    """Each row's instrument id by ISIN, in bounded batches inside the caller's transaction.
    New instruments take their ids in file order, as they did one row at a time.
    """
    size = _UPSERT_BATCH_SIZE if batch_size is None else batch_size
    ids: dict[str, int] = {}
    for start in range(0, len(rows), size):
        chunk = rows[start : start + size]
        statement = insert(Instrument).values(
            [
                {
                    "isin": row.isin,
                    "symbol": row.symbol,
                    "name": row.name,
                    "asset_class": AssetClass.EQUITY,
                }
                for row in chunk
            ]
        )
        upsert = statement.on_conflict_do_update(
            index_elements=[Instrument.isin],
            set_={"symbol": statement.excluded.symbol, "name": statement.excluded.name},
        ).returning(Instrument.isin, Instrument.id)
        for isin, instrument_id in session.execute(upsert):
            ids[isin] = instrument_id
    return ids


def _placements(session: Session, instrument_ids: list[int]) -> dict[int, InstrumentSector]:
    """The current sector of each instrument, locked so a sector confirmed or chosen meanwhile
    waits for this import, then checks against what it wrote.
    """
    found = session.scalars(
        select(InstrumentSector)
        .where(InstrumentSector.instrument_id == func.any(instrument_ids))
        .order_by(InstrumentSector.instrument_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return {placement.instrument_id: placement for placement in found}


def _place(
    session: Session,
    instrument_id: int,
    current: InstrumentSector | None,
    row: Constituent,
    now: datetime,
) -> None:
    if current is not None and current.basis is SectorBasis.MANUAL:
        current.nse_industry = row.industry
        return
    placement = place(row.name, row.industry)
    before = {"sector": current.sector_code, "basis": current.basis.value} if current else None
    after = {"sector": placement.sector_code, "basis": placement.basis.value}
    if current is None:
        session.add(
            InstrumentSector(
                instrument_id=instrument_id,
                sector_code=placement.sector_code,
                basis=placement.basis,
                reason=placement.reason,
                nse_industry=row.industry,
                updated_at=now,
            )
        )
    elif before == after and current.nse_industry == row.industry:
        return
    else:
        current.sector_code = placement.sector_code
        current.basis = placement.basis
        current.reason = placement.reason
        current.nse_industry = row.industry
        current.updated_at = now
    if before != after:
        session.add(
            AuditLog(
                occurred_at=now,
                actor=ACTOR,
                action="place_in_sector",
                entity_type="instrument",
                entity_id=row.isin,
                before=before,
                after=after,
            )
        )


def import_constituents(
    session: Session,
    store: RawStore,
    *,
    index_code: str,
    as_of: date,
    file_name: str,
    content: bytes,
    now: datetime,
) -> ImportResult:
    """Load one file in the caller's transaction. Files must arrive in date order, since each
    closes the memberships of instruments it no longer lists. Imports of one index wait for
    each other until the earlier one's transaction ends, so the later one sees its date.
    """
    if as_of > now.astimezone(IST).date():
        raise ConstituentFileError(f"{as_of} is in the future; give the date the file describes")
    parsed = parse_constituents(content)
    rows = parsed.rows
    session.execute(select(func.pg_advisory_xact_lock(_lock_key(index_code))))
    latest = session.scalar(
        select(IndexImport.as_of)
        .where(IndexImport.index_code == index_code)
        .order_by(IndexImport.as_of.desc())
        .limit(1)
    )
    if latest is not None and as_of <= latest:
        raise OutOfOrderError(
            f"{index_code} already has a file as of {latest}; load files in date order"
        )
    artifact = store.put(
        session,
        source=Source.NSE_INDICES,
        name=file_name,
        content=content,
        content_type="text/csv",
        fetched_at=now,
    )
    sync_sectors(session)
    record = IndexImport(
        index_code=index_code,
        as_of=as_of,
        raw_artifact_id=artifact.id,
        imported_at=now,
        members=len(rows),
        added=0,
        removed=0,
        skipped=len(parsed.skipped),
    )
    session.add(record)
    session.flush()

    open_rows = {
        membership.instrument_id: membership
        for membership in session.scalars(
            select(IndexMembership).where(
                IndexMembership.index_code == index_code, IndexMembership.valid_to.is_(None)
            )
        )
    }
    # One statement for the instruments and one for their sectors, not a few round trips a
    # row: an import of the Nifty 500 made about 3,000.
    ids = _upsert_instruments(session, rows)
    placements = _placements(session, list(ids.values()))
    listed: set[int] = set()
    for row in rows:
        instrument_id = ids[row.isin]
        listed.add(instrument_id)
        if instrument_id not in open_rows:
            session.add(
                IndexMembership(
                    index_code=index_code,
                    instrument_id=instrument_id,
                    valid_from=as_of,
                    added_by_import_id=record.id,
                )
            )
            record.added += 1
        _place(session, instrument_id, placements.get(instrument_id), row, now)
    gone = [instrument_id for instrument_id in open_rows if instrument_id not in listed]
    if gone:
        session.execute(
            update(IndexMembership)
            .where(
                IndexMembership.index_code == index_code,
                IndexMembership.valid_to.is_(None),
                IndexMembership.instrument_id == func.any(gone),
            )
            .values(valid_to=as_of, removed_by_import_id=record.id)
        )
    record.removed = len(gone)
    session.flush()

    placed = list(
        session.execute(
            select(InstrumentSector.sector_code, InstrumentSector.basis).where(
                InstrumentSector.instrument_id == func.any(list(listed))
            )
        )
    )
    sectors: dict[str, int] = {}
    for code, _basis in placed:
        sectors[code] = sectors.get(code, 0) + 1
    return ImportResult(
        import_id=record.id,
        members=len(rows),
        added=record.added,
        removed=record.removed,
        skipped=record.skipped,
        sectors=sectors,
        to_review=sum(1 for _code, basis in placed if basis is SectorBasis.NAME_RULE),
    )
