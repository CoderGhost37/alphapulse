import json
import logging
import re
import zlib
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import IndexMembership, Instrument, UpstoxInstrument
from alphapulse.models.enums import Source, UpstoxSegment
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500
from alphapulse.upstox.client import InstrumentsFile, UpstoxClient, open_client
from alphapulse.upstox.keys import EquityKey, IndexKey, UpstoxKey

log = logging.getLogger(__name__)

# The NSE file inflates to about 30 MB (91,430 records on 19 Nov 2026).
MAX_JSON_BYTES = 200 * 1024 * 1024
# The file listed 9,903 NSE_EQ records on 19 Nov 2026. A file far below that is broken.
EQUITY_FLOOR = 5_000
ARTIFACT_NAME = "NSE.json.gz NSE_EQ and NSE_INDEX records"
ARTIFACT_TYPE = "application/x-ndjson"
_ISIN = re.compile(r"IN[A-Z0-9]{10}")
_INDEX_PREFIX = "NSE_INDEX|"


class InstrumentsFileError(ValueError):
    pass


class CatalogueGateError(RuntimeError):
    pass


class NotListedError(LookupError):
    pass


@dataclass(frozen=True)
class Listing:
    key: UpstoxKey
    trading_symbol: str
    name: str
    series: str
    security_type: str | None

    def columns(self) -> dict[str, object]:
        isin = self.key.isin if isinstance(self.key, EquityKey) else None
        return {
            "instrument_key": self.key.wire(),
            "segment": UpstoxSegment.NSE_EQ if isin else UpstoxSegment.NSE_INDEX,
            "isin": isin,
            "trading_symbol": self.trading_symbol,
            "name": self.name,
            "series": self.series,
            "security_type": self.security_type,
        }


@dataclass(frozen=True)
class ParsedFile:
    listings: tuple[Listing, ...]
    problems: Mapping[str, int]


@dataclass(frozen=True)
class SyncResult:
    file_date: date
    equities: int
    indices: int
    added: int
    changed: int
    removed: int
    returned: int
    problems: Mapping[str, int]

    @property
    def rows_changed(self) -> int:
        return self.added + self.changed + self.removed + self.returned


def _inflate(content: bytes) -> bytes:
    inflater = zlib.decompressobj(wbits=31)
    try:
        data = inflater.decompress(content, MAX_JSON_BYTES + 1)
    except zlib.error as error:
        raise InstrumentsFileError(f"the instruments file is not gzip: {error}") from error
    if len(data) > MAX_JSON_BYTES:
        raise InstrumentsFileError(f"the instruments file inflates past {MAX_JSON_BYTES} bytes")
    if not inflater.eof:
        raise InstrumentsFileError("the instruments file ends early")
    return data


def _text(record: Mapping[str, object], field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise InstrumentsFileError(f"a {record.get('segment')} record has no {field}")
    return value


def parse_instruments_file(content: bytes) -> ParsedFile:
    try:
        records = json.loads(_inflate(content), parse_float=Decimal)
    except ValueError as error:
        raise InstrumentsFileError(f"the instruments file is not JSON: {error}") from error
    if not isinstance(records, list):
        raise InstrumentsFileError("the instruments file is not a JSON array")
    listings: dict[str, Listing] = {}
    problems: Counter[str] = Counter()
    for record in records:
        if not isinstance(record, dict):
            raise InstrumentsFileError("the instruments file holds something other than records")
        segment = record.get("segment")
        if segment not in (UpstoxSegment.NSE_EQ, UpstoxSegment.NSE_INDEX):
            continue
        wire = _text(record, "instrument_key")
        key: UpstoxKey
        if segment == UpstoxSegment.NSE_EQ:
            isin = _text(record, "isin")
            if not _ISIN.fullmatch(isin):
                problems["not_indian_isin"] += 1
                continue
            key = EquityKey(isin)
            if wire != key.wire():
                problems["key_not_isin"] += 1
                continue
        else:
            if not wire.startswith(_INDEX_PREFIX):
                problems["index_key_not_index"] += 1
                continue
            key = IndexKey(wire.removeprefix(_INDEX_PREFIX))
        if wire in listings:
            problems["repeated_key"] += 1
            continue
        security_type = record.get("security_type")
        listings[wire] = Listing(
            key=key,
            trading_symbol=_text(record, "trading_symbol"),
            name=_text(record, "name"),
            series=_text(record, "instrument_type"),
            security_type=security_type if isinstance(security_type, str) else None,
        )
    return ParsedFile(tuple(listings[wire] for wire in sorted(listings)), dict(problems))


def kept_records_artifact(parsed: ParsedFile) -> bytes:
    return b"".join(
        json.dumps(listing.columns(), sort_keys=True, ensure_ascii=False).encode() + b"\n"
        for listing in parsed.listings
    )


def _gate(session: Session, parsed: ParsedFile) -> None:
    equities = sum(isinstance(listing.key, EquityKey) for listing in parsed.listings)
    listed = session.scalar(
        select(func.count()).where(
            UpstoxInstrument.segment == UpstoxSegment.NSE_EQ, UpstoxInstrument.removed_on.is_(None)
        )
    )
    least = max(EQUITY_FLOOR, -(-9 * (listed or 0) // 10))
    if equities < least:
        raise CatalogueGateError(
            f"the instruments file lists {equities} NSE listings, fewer than {least}, against "
            f"{listed} listed now, so nothing was written"
        )
    if not any(
        isinstance(listing.key, IndexKey) and listing.trading_symbol == NIFTY_500
        for listing in parsed.listings
    ):
        raise CatalogueGateError(f"the instruments file has no {NIFTY_500} index")


def sync_instruments(
    session: Session, store: RawStore, file: InstrumentsFile, now: datetime
) -> SyncResult:
    parsed = parse_instruments_file(file.content)
    file_date = (file.last_modified or now).astimezone(IST).date()
    _gate(session, parsed)
    artifact = store.put(
        session,
        source=Source.UPSTOX,
        name=ARTIFACT_NAME,
        content=kept_records_artifact(parsed),
        content_type=ARTIFACT_TYPE,
        fetched_at=now,
    )
    existing = {row.instrument_key: row for row in session.scalars(select(UpstoxInstrument))}
    new_rows: list[dict[str, object]] = []
    changed = returned = 0
    for listing in parsed.listings:
        columns = listing.columns()
        row = existing.get(listing.key.wire())
        if row is None:
            new_rows.append({**columns, "first_seen_on": file_date, "raw_artifact_id": artifact.id})
            continue
        if row.removed_on is not None:
            returned += 1
        elif any(getattr(row, name) != value for name, value in columns.items()):
            changed += 1
        else:
            continue
        for name, value in columns.items():
            setattr(row, name, value)
        row.removed_on = None
        row.raw_artifact_id = artifact.id
    kept = {listing.key.wire() for listing in parsed.listings}
    removed = 0
    for wire, row in existing.items():
        if row.removed_on is None and wire not in kept:
            row.removed_on = file_date
            row.raw_artifact_id = artifact.id
            removed += 1
    if new_rows:
        session.execute(insert(UpstoxInstrument), new_rows)
    session.flush()
    equities = sum(isinstance(listing.key, EquityKey) for listing in parsed.listings)
    return SyncResult(
        file_date=file_date,
        equities=equities,
        indices=len(parsed.listings) - equities,
        added=len(new_rows),
        changed=changed,
        removed=removed,
        returned=returned,
        problems=parsed.problems,
    )


def listed_counts(session: Session) -> dict[UpstoxSegment, int]:
    rows = session.execute(
        select(UpstoxInstrument.segment, func.count())
        .where(UpstoxInstrument.removed_on.is_(None))
        .group_by(UpstoxInstrument.segment)
    )
    return {segment: 0 for segment in UpstoxSegment} | {segment: n for segment, n in rows}


def equity_keys(session: Session, isins: Collection[str]) -> dict[str, EquityKey]:
    listed = session.scalars(
        select(UpstoxInstrument.isin).where(
            UpstoxInstrument.isin.in_(isins), UpstoxInstrument.removed_on.is_(None)
        )
    )
    return {isin: EquityKey(isin) for isin in listed if isin is not None}


def index_key(session: Session, index_code: str) -> IndexKey:
    wire = session.scalars(
        select(UpstoxInstrument.instrument_key).where(
            UpstoxInstrument.segment == UpstoxSegment.NSE_INDEX,
            UpstoxInstrument.trading_symbol == index_code,
            UpstoxInstrument.removed_on.is_(None),
        )
    ).one_or_none()
    if wire is None:
        raise NotListedError(f"{index_code} is not in Upstox's latest instruments file")
    return IndexKey(wire.removeprefix(_INDEX_PREFIX))


def listed_index_keys(session: Session, keys: Collection[IndexKey]) -> set[IndexKey]:
    """The keys among `keys` that Upstox lists now. Only NSE indices are kept in the catalogue,
    so an index of another segment counts as listed.
    """
    wires = {key.wire(): key for key in keys}
    listed = session.scalars(
        select(UpstoxInstrument.instrument_key).where(
            UpstoxInstrument.instrument_key.in_(wires), UpstoxInstrument.removed_on.is_(None)
        )
    )
    return {wires[wire] for wire in listed} | {
        key for key in keys if key.segment != UpstoxSegment.NSE_INDEX
    }


def nifty_500_members(session: Session) -> tuple[list[tuple[int, EquityKey]], list[str]]:
    """Each current Nifty 500 member on Upstox, by instrument id and in ISIN order, and the
    ISINs of the members that are not.
    """
    members = session.execute(
        select(Instrument.id, Instrument.isin)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .where(IndexMembership.index_code == NIFTY_500, IndexMembership.valid_to.is_(None))
        .order_by(Instrument.isin)
    ).all()
    keys = equity_keys(session, [isin for _, isin in members])
    return (
        [(id_, keys[isin]) for id_, isin in members if isin in keys],
        [isin for _, isin in members if isin not in keys],
    )


def sync_from(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    result = sync_instruments(context.session, store, client.instruments_file(), context.started_at)
    log.info("Upstox instruments synced", extra=asdict(result))
    return result.rows_changed


def upstox_instruments(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return sync_from(context, client, RawStore(settings.raw_data_dir))
