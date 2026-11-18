"""What the UI reads and changes about the research universe: an index's members today, the
sector each is studied in and why, AMFI's market-cap category for each, the files loaded,
Kushagra's own sector choices, and a new constituent file or AMFI list he uploads.
"""

import re
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from decimal import Context, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from alphapulse.clock import Clock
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
from alphapulse.models.enums import CapCategory, SectorBasis
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe import amfi_caps, caps
from alphapulse.universe.amfi_caps import CapFileError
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
MAX_CAP_FILE_BYTES = amfi_caps.MAX_FILE_BYTES
_ISIN = re.compile(r"IN[A-Z0-9]{9}[0-9]")
# Enough digits for any `Crore`, so turning one into text never rounds it.
_CRORE_DIGITS = Context(prec=38)


def _exact(value: Decimal) -> str:
    return format(value.normalize(_CRORE_DIGITS), "f")


# An exact decimal leaves the API as a plain string without Postgres's padding, never a float.
ExactDecimal = Annotated[Decimal, PlainSerializer(_exact, return_type=str)]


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


class ListedCap(BaseModel):
    status: Literal["listed"]
    category: CapCategory
    rank: int
    average_crore: ExactDecimal = Field(
        description="AMFI's six-month average market cap across exchanges, in INR crore, "
        "exactly as its file states it."
    )


class NotInListCap(BaseModel):
    """A list is in use and this ISIN is not on it. Matching is by exact ISIN only."""

    status: Literal["not_in_list"]


class NotLoadedCap(BaseModel):
    """No AMFI list had been loaded by then."""

    status: Literal["not_loaded"]


MemberCap = Annotated[ListedCap | NotInListCap | NotLoadedCap, Field(discriminator="status")]


class UniverseMemberOut(MemberOut):
    cap: MemberCap


class CapListOut(BaseModel):
    capture_id: int
    period_end: date = Field(description="The last day of the six months the averages cover.")
    entries: int
    captured_at: IstDatetime = Field(description="When AlphaPulse captured this upload.")
    in_use: bool = Field(description="Whether this capture is the one in use now.")
    file: ArtifactRef = Field(description="The file as this upload stored it, unchanged.")


class MemberCounts(BaseModel):
    members: int
    large: int
    mid: int
    small: int
    not_in_list: int


class CapImportOut(BaseModel):
    outcome: caps.CaptureOutcome = Field(
        description="unchanged: the file was already the latest for its period, and nothing "
        "was written. in_use: captured and in use. history: captured, but a list for a later "
        "period stays in use."
    )
    uploaded: CapListOut
    in_use: CapListOut
    members: MemberCounts = Field(description="Current Nifty 500 members on the list in use.")


class IsinCapOut(BaseModel):
    isin: str
    company_name: str | None = Field(description="As AMFI's list names it, when listed.")
    cap: MemberCap


class CapLookupOut(BaseModel):
    as_of: IstDatetime
    cap_list: CapListOut | None = Field(description="The list in use at `as_of`.")
    caps: list[IsinCapOut] = Field(
        description="One per distinct ISIN after trimming and uppercasing, "
        "in first-occurrence order."
    )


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
    cap_list: CapListOut | None = Field(description="The AMFI list in use now, if any.")
    sectors: list[SectorOut] = Field(description="Every sector, in the funnel's order.")
    members: list[UniverseMemberOut] = Field(description="Current members, by sector then name.")


class SectorChoice(BaseModel):
    sector_code: str


class Problem(BaseModel):
    detail: str


def _problems(*codes: int) -> dict[int | str, dict[str, Any]]:
    return {code: {"model": Problem} for code in codes}


def _body(media_type: str, limit: int) -> Callable[[Request], Awaitable[bytes]]:
    """A dependency for a file sent as the raw request body, refused before it is read in full
    when it is too large.
    """

    async def read(request: Request) -> bytes:
        sent = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if sent != media_type:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"send the file as {media_type}"
            )
        too_large = HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"the file is larger than {limit:,} bytes"
        )
        if int(request.headers.get("content-length") or 0) > limit:
            raise too_large
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise too_large
        return bytes(body)

    return read


_csv_body = _body("text/csv", MAX_FILE_BYTES)
_xlsx_body = _body(XLSX_MEDIA_TYPE, MAX_CAP_FILE_BYTES)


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


def _cap(state: caps.CapState) -> ListedCap | NotInListCap | NotLoadedCap:
    match state:
        case caps.Listed():
            return ListedCap(
                status="listed",
                category=state.category,
                rank=state.rank,
                average_crore=state.average_crore,
            )
        case caps.Unlisted.NOT_IN_LIST:
            return NotInListCap(status="not_in_list")
        case caps.Unlisted.NOT_LOADED:
            return NotLoadedCap(status="not_loaded")


def _cap_list_out(db: Session, capture: caps.Capture, in_use: caps.Capture | None) -> CapListOut:
    return CapListOut(
        capture_id=capture.id,
        period_end=capture.period_end,
        entries=capture.entries,
        captured_at=capture.captured_at,
        in_use=in_use is not None and capture.id == in_use.id,
        file=ArtifactRef.of(db.get_one(RawArtifact, capture.raw_artifact_id)),
    )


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
def get_universe(db: Db, now: Now, index: IndexCode = NIFTY_500) -> UniverseOut:
    """The index's current members, each with its category on the AMFI list in use now."""
    sectors = list(db.scalars(select(Sector).order_by(Sector.sort_order)))
    order = {sector.code: sector.sort_order for sector in sectors}
    rows = db.execute(
        select(Instrument, InstrumentSector, IndexMembership.valid_from)
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .where(IndexMembership.index_code == index, IndexMembership.valid_to.is_(None))
    ).all()
    classes = caps.cap_classes(db, at=now, isins=[instrument.isin for instrument, _, _ in rows])
    members = sorted(
        (
            UniverseMemberOut(
                **_member_out(instrument, placement, since).model_dump(),
                cap=_cap(classes.state(instrument.isin)),
            )
            for instrument, placement, since in rows
        ),
        key=lambda member: (order.get(member.sector_code, len(order)), member.name),
    )
    imports = _imports(db, IndexImport.index_code == index)
    in_use = classes.in_use
    return UniverseOut(
        index_code=index,
        latest_import=imports[0] if imports else None,
        cap_list=_cap_list_out(db, in_use, in_use) if in_use else None,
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


@router.get("/cap-lists")
def list_cap_lists(
    db: Db, now: Now, limit: Annotated[int, Query(ge=1, le=200)] = 20
) -> list[CapListOut]:
    """AMFI lists captured, newest capture first."""
    in_use = caps.selected(db, at=now)
    return [_cap_list_out(db, capture, in_use) for capture in caps.captures(db, limit=limit)]


@router.post(
    "/cap-lists",
    status_code=status.HTTP_201_CREATED,
    responses=_problems(413, 415, 422)
    | {
        200: {
            "model": CapImportOut,
            "description": "The file was already the latest for its period. Nothing changed.",
        }
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def upload_cap_list(
    content: Annotated[bytes, Depends(_xlsx_body)],
    file_name: Annotated[str, Query(min_length=1, max_length=255)],
    db: Db,
    request: Request,
    response: Response,
) -> CapImportOut:
    """Load AMFI's market-cap list as downloaded, all of it or none. The period comes from the
    file's title. A list for an older period is kept as history.
    """
    if not content.startswith(b"PK\x03\x04"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "the file is not an XLSX workbook"
        )
    store: RawStore = request.app.state.raw_store
    # Read inside the import's lock, so the later of two uploads gets the later time.
    clock: Clock = request.app.state.clock
    try:
        result = caps.import_cap_file(db, store, file_name=file_name, content=content, clock=clock)
    except CapFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    if result.outcome is caps.CaptureOutcome.UNCHANGED:
        response.status_code = status.HTTP_200_OK
    counts = result.members
    return CapImportOut(
        outcome=result.outcome,
        uploaded=_cap_list_out(db, result.uploaded, result.in_use),
        in_use=_cap_list_out(db, result.in_use, result.in_use),
        members=MemberCounts(
            members=counts.members,
            large=counts.large,
            mid=counts.mid,
            small=counts.small,
            not_in_list=counts.not_in_list,
        ),
    )


@router.get("/caps", responses=_problems(422))
def lookup_caps(
    db: Db,
    now: Now,
    isin: Annotated[
        list[str], Query(min_length=1, max_length=500, description="One to 500 ISINs.")
    ],
    as_of: Annotated[
        datetime | None,
        Query(description="Read the list in use at this moment. Defaults to now."),
    ] = None,
) -> CapLookupOut:
    """Each ISIN's category on the AMFI list in use at `as_of`, matched by exact ISIN.

    This is the classification AlphaPulse had at that moment, not index membership then.
    """
    moment = as_of or now
    if moment.tzinfo is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "as_of needs a time zone")
    asked = list(dict.fromkeys(code.strip().upper() for code in isin))
    wrong = [code for code in asked if not _ISIN.fullmatch(code)]
    if wrong:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"not an ISIN: {wrong[0]!r}")
    classes = caps.cap_classes(db, at=moment, isins=asked)
    states = {code: classes.state(code) for code in asked}
    in_use = classes.in_use
    return CapLookupOut(
        as_of=moment,
        cap_list=_cap_list_out(db, in_use, caps.selected(db, at=now)) if in_use else None,
        caps=[
            IsinCapOut(
                isin=code,
                company_name=state.company_name if isinstance(state, caps.Listed) else None,
                cap=_cap(state),
            )
            for code, state in states.items()
        ],
    )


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
