"""What the UI reads and changes about the research universe: an index's members today, the
sector each is studied in and why, the files loaded, Kushagra's own sector choices, and a new
constituent file he uploads.
"""

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from alphapulse.fund_api import ArtifactRef
from alphapulse.models import (
    AuditLog,
    IndexImport,
    IndexMembership,
    Instrument,
    InstrumentSector,
    RawArtifact,
    Sector,
)
from alphapulse.models.enums import SectorBasis
from alphapulse.raw_store import RawStore
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe.importer import (
    NIFTY_500,
    ConstituentFileError,
    OutOfOrderError,
    import_constituents,
)
from alphapulse.universe.sectors import UnknownIndustryError

IndexCode = Annotated[str, Query(description="The index, as its file is loaded.")]

# The Nifty 500 file is about 33 kB, so this leaves room for any real list.
MAX_FILE_BYTES = 1024 * 1024


class SectorOut(BaseModel):
    code: str
    name: str
    nse_industry: str
    members: int
    to_review: int = Field(description="Members placed by a name rule, not yet set by hand.")


class MemberOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    basis: SectorBasis
    reason: str
    nse_industry: str
    member_since: date


class ImportOut(BaseModel):
    id: int
    index_code: str
    as_of: date
    imported_at: IstDatetime
    members: int
    added: int
    removed: int
    skipped: int = Field(description="Placeholder rows left out of the file.")
    artifact: ArtifactRef


class ImportedOut(ImportOut):
    to_review: int = Field(
        description="Current members placed by a name rule, not yet confirmed or set by hand."
    )


class UniverseOut(BaseModel):
    index_code: str
    latest_import: ImportOut | None
    sectors: list[SectorOut] = Field(description="Every sector, in the funnel's order.")
    members: list[MemberOut] = Field(description="Current members, by sector then name.")


class SectorChoice(BaseModel):
    sector_code: str


class Problem(BaseModel):
    detail: str


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": Problem} for code in codes}


async def _csv_body(request: Request) -> bytes:
    """The request body, refused before it is read in full when it is too large."""
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type != "text/csv":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "send the file as text/csv")
    too_large = HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE, f"the file is larger than {MAX_FILE_BYTES:,} bytes"
    )
    if int(request.headers.get("content-length") or 0) > MAX_FILE_BYTES:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FILE_BYTES:
            raise too_large
    return bytes(body)


router = APIRouter(prefix="/api/universe", tags=["universe"])


def _imports(db: Session, *where: ColumnElement[bool]) -> list[ImportOut]:
    rows = db.execute(
        select(IndexImport, RawArtifact)
        .join(RawArtifact)
        .where(*where)
        .order_by(IndexImport.as_of.desc())
    )
    return [
        ImportOut(
            id=record.id,
            index_code=record.index_code,
            as_of=record.as_of,
            imported_at=record.imported_at,
            members=record.members,
            added=record.added,
            removed=record.removed,
            skipped=record.skipped,
            artifact=ArtifactRef.of(artifact),
        )
        for record, artifact in rows
    ]


def _member_out(instrument: Instrument, placement: InstrumentSector, since: date) -> MemberOut:
    return MemberOut(
        isin=instrument.isin,
        symbol=instrument.symbol,
        name=instrument.name,
        sector_code=placement.sector_code,
        basis=placement.basis,
        reason=placement.reason,
        nse_industry=placement.nse_industry,
        member_since=since,
    )


@router.get("")
def get_universe(db: Db, index: IndexCode = NIFTY_500) -> UniverseOut:
    sectors = list(db.scalars(select(Sector).order_by(Sector.sort_order)))
    order = {sector.code: sector.sort_order for sector in sectors}
    rows = db.execute(
        select(Instrument, InstrumentSector, IndexMembership.valid_from)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .where(IndexMembership.index_code == index, IndexMembership.valid_to.is_(None))
    ).all()
    members = sorted(
        (_member_out(instrument, placement, since) for instrument, placement, since in rows),
        key=lambda member: (order.get(member.sector_code, len(order)), member.name),
    )
    imports = _imports(db, IndexImport.index_code == index)
    return UniverseOut(
        index_code=index,
        latest_import=imports[0] if imports else None,
        sectors=[
            SectorOut(
                code=sector.code,
                name=sector.name,
                nse_industry=sector.nse_industry,
                members=sum(1 for m in members if m.sector_code == sector.code),
                to_review=sum(
                    1
                    for m in members
                    if m.sector_code == sector.code and m.basis is SectorBasis.NAME_RULE
                ),
            )
            for sector in sectors
        ],
        members=members,
    )


@router.get("/imports")
def list_imports(db: Db, index: IndexCode = NIFTY_500) -> list[ImportOut]:
    return _imports(db, IndexImport.index_code == index)


@router.post(
    "/imports",
    status_code=status.HTTP_201_CREATED,
    responses=_problems(409, 413, 415),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def upload_constituents(
    content: Annotated[bytes, Depends(_csv_body)],
    as_of: Annotated[date, Query(description="The date the file describes.")],
    file_name: Annotated[str, Query(min_length=1, max_length=255)],
    db: Db,
    now: Now,
    request: Request,
    index: IndexCode = NIFTY_500,
) -> ImportedOut:
    """Load a constituent file as downloaded. It sets the index's members as of its date, so
    files go in date order. All of it loads or none of it does.
    """
    store: RawStore = request.app.state.raw_store
    try:
        result = import_constituents(
            db,
            store,
            index_code=index,
            as_of=as_of,
            file_name=file_name,
            content=content,
            now=now,
        )
    except OutOfOrderError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except (ConstituentFileError, UnknownIndustryError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    (record,) = _imports(db, IndexImport.id == result.import_id)
    return ImportedOut(**record.model_dump(), to_review=result.to_review)


def _locked_placement(db: Session, isin: str) -> tuple[Instrument, InstrumentSector]:
    found = db.execute(
        select(Instrument, InstrumentSector)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .where(Instrument.isin == isin.upper())
        .with_for_update(of=InstrumentSector)
    ).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{isin} has no sector yet")
    instrument, placement = found
    return instrument, placement


def _set_by_hand(
    db: Session,
    instrument: Instrument,
    placement: InstrumentSector,
    *,
    sector_code: str,
    reason: str,
    action: str,
    now: datetime,
) -> None:
    before = {"sector": placement.sector_code, "basis": placement.basis.value}
    if before == {"sector": sector_code, "basis": SectorBasis.MANUAL.value}:
        return
    before["reason"] = placement.reason
    placement.sector_code = sector_code
    placement.basis = SectorBasis.MANUAL
    placement.reason = reason
    placement.updated_at = now
    db.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="instrument",
            entity_id=instrument.isin,
            before=before,
            after={"sector": sector_code, "basis": SectorBasis.MANUAL.value, "reason": reason},
        )
    )


def _member(db: Session, instrument: Instrument, placement: InstrumentSector) -> MemberOut:
    # The import that placed an instrument also opened its membership, so there is one.
    since = db.execute(
        select(IndexMembership.valid_from)
        .where(IndexMembership.instrument_id == instrument.id)
        .order_by(IndexMembership.valid_from.desc())
        .limit(1)
    ).scalar_one()
    return _member_out(instrument, placement, since)


@router.put("/instruments/{isin}/sector", responses=_problems(404))
def choose_sector(isin: str, choice: SectorChoice, db: Db, now: Now) -> MemberOut:
    """Set an instrument's sector by hand. Later imports keep it."""
    instrument, placement = _locked_placement(db, isin)
    if db.get(Sector, choice.sector_code) is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"no sector {choice.sector_code!r}"
        )
    _set_by_hand(
        db,
        instrument,
        placement,
        sector_code=choice.sector_code,
        reason="Set by Kushagra",
        action="place_in_sector",
        now=now,
    )
    db.commit()
    return _member(db, instrument, placement)


@router.post("/instruments/{isin}/sector/confirm", responses=_problems(404, 409))
def confirm_sector(isin: str, seen: SectorChoice, db: Db, now: Now) -> MemberOut:
    """Keep an instrument in the sector it is in now, so later imports leave it there.

    `sector_code` is the sector Kushagra saw. If the placement has moved since, nothing is
    saved and the answer is 409. Confirming again changes nothing.
    """
    instrument, placement = _locked_placement(db, isin)
    if placement.sector_code != seen.sector_code:
        current = db.get_one(Sector, placement.sector_code)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{instrument.name} is in {current.name} now. Check it again before confirming.",
        )
    _set_by_hand(
        db,
        instrument,
        placement,
        sector_code=placement.sector_code,
        reason=f"Confirmed by Kushagra ({placement.reason})",
        action="confirm_sector",
        now=now,
    )
    db.commit()
    return _member(db, instrument, placement)
