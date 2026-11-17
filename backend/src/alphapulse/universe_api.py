"""What the UI reads and changes about the research universe: an index's members today, the
sector each is studied in and why, the files loaded, and Kushagra's own sector choices.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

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
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe.importer import NIFTY_500

IndexCode = Annotated[str, Query(description="The index, as its file is loaded.")]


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


class UniverseOut(BaseModel):
    index_code: str
    latest_import: ImportOut | None
    sectors: list[SectorOut] = Field(description="Every sector, in the funnel's order.")
    members: list[MemberOut] = Field(description="Current members, by sector then name.")


class SectorChoice(BaseModel):
    sector_code: str


router = APIRouter(prefix="/api/universe", tags=["universe"])


def _imports(db: Db, index_code: str) -> list[ImportOut]:
    rows = db.execute(
        select(IndexImport, RawArtifact)
        .join(RawArtifact)
        .where(IndexImport.index_code == index_code)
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
    imports = _imports(db, index)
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
    return _imports(db, index)


@router.put("/instruments/{isin}/sector")
def choose_sector(isin: str, choice: SectorChoice, db: Db, now: Now) -> MemberOut:
    """Set an instrument's sector by hand. Later imports keep it."""
    found = db.execute(
        select(Instrument, InstrumentSector)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .where(Instrument.isin == isin.upper())
    ).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{isin} has no sector yet")
    if db.get(Sector, choice.sector_code) is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"no sector {choice.sector_code!r}"
        )
    instrument, placement = found
    before = {"sector": placement.sector_code, "basis": placement.basis.value}
    placement.sector_code = choice.sector_code
    placement.basis = SectorBasis.MANUAL
    placement.reason = "Set by Kushagra"
    placement.updated_at = now
    db.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="place_in_sector",
            entity_type="instrument",
            entity_id=instrument.isin,
            before=before,
            after={"sector": choice.sector_code, "basis": SectorBasis.MANUAL.value},
        )
    )
    since = db.scalar(
        select(IndexMembership.valid_from)
        .where(IndexMembership.instrument_id == instrument.id)
        .order_by(IndexMembership.valid_from.desc())
        .limit(1)
    )
    db.commit()
    return _member_out(instrument, placement, since or now.date())
