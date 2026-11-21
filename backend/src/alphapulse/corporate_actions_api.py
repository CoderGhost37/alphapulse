"""Corporate actions files from nseindia.com: upload one, list what each held, and every
disagreement between the sources of a bonus or split.
"""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select, union
from sqlalchemy.orm import Session

from alphapulse.corporate_actions import share_actions
from alphapulse.corporate_actions.importer import MAX_FILE_BYTES, import_nse_file
from alphapulse.corporate_actions.nse_file import NseFileError
from alphapulse.corporate_actions.share_actions import Dispute
from alphapulse.fund_api import ArtifactRef
from alphapulse.http_body import problems, raw_body
from alphapulse.models import ActionFile, FiledAction, Instrument, ListedActionSnapshot, RawArtifact
from alphapulse.models.enums import ListedAction, Source
from alphapulse.raw_store import RawStore
from alphapulse.system_api import Db, IstDatetime, Now

FILE_LIMIT = 20

router = APIRouter(prefix="/api/corporate-actions", tags=["corporate actions"])
_csv_body = raw_body("text/csv", MAX_FILE_BYTES)


class FileProblemOut(BaseModel):
    line: int = Field(description="The line of the file, counting the header as line 1.")
    symbol: str
    purpose: str
    ex_date: str = Field(description="The ex-date as the file states it.")
    reason: str


class ActionFileOut(BaseModel):
    id: int
    file_name: str
    uploaded_at: IstDatetime
    artifact: ArtifactRef
    lines: int
    added: int = Field(description="Bonuses and splits stored from it; a line can state two.")
    already_stored: int = Field(description="The same action and ratio from an earlier file.")
    listed_by_upstox: int = Field(description="The same action and ratio in Upstox's feed.")
    dividends: int
    other: int = Field(description="Lines with any other purpose, only counted.")
    problems: list[FileProblemOut] = Field(
        description="Each line naming a bonus or split that could not be read or matched."
    )


class StatementOut(BaseModel):
    source: Source
    kind: ListedAction
    ex_date: date
    ratio_from: int
    ratio_to: int
    details: str
    raw_artifact_id: int


class DisputeOut(BaseModel):
    isin: str
    label: str
    kind: ListedAction
    text: str
    statements: list[StatementOut]


class ImportedFileOut(ActionFileOut):
    disputes: list[DisputeOut] = Field(
        description="Every disagreement on the instruments the file names, after it loaded."
    )


def _file_out(row: ActionFile, artifact: RawArtifact) -> dict[str, Any]:
    return {
        "id": row.id,
        "file_name": row.file_name,
        "uploaded_at": row.uploaded_at,
        "artifact": ArtifactRef.of(artifact),
        "lines": row.lines,
        "added": row.added,
        "already_stored": row.already_stored,
        "listed_by_upstox": row.listed_by_upstox,
        "dividends": row.dividends,
        "other": row.other,
        "problems": row.problems,
    }


def _disputes_out(db: Session, disputes: list[Dispute]) -> list[DisputeOut]:
    ids = {dispute.statements[0].instrument_id for dispute in disputes}
    instruments = {
        row.id: row for row in db.scalars(select(Instrument).where(Instrument.id.in_(ids)))
    }
    found = []
    for dispute in disputes:
        instrument = instruments[dispute.statements[0].instrument_id]
        found.append(
            DisputeOut(
                isin=instrument.isin,
                label=instrument.symbol or instrument.name,
                kind=dispute.kind,
                text=dispute.text(),
                statements=[
                    StatementOut(
                        source=s.source,
                        kind=s.action.kind,
                        ex_date=s.action.ex_date,
                        ratio_from=s.action.ratio_from,
                        ratio_to=s.action.ratio_to,
                        details=s.details,
                        raw_artifact_id=s.raw_artifact_id,
                    )
                    for s in dispute.statements
                ],
            )
        )
    return sorted(found, key=lambda d: (d.label, d.statements[0].ex_date))


@router.post(
    "/files",
    status_code=status.HTTP_201_CREATED,
    responses=problems(413, 415, 422),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def upload_file(
    content: Annotated[bytes, Depends(_csv_body)],
    file_name: Annotated[str, Query(min_length=1, max_length=255)],
    db: Db,
    now: Now,
    request: Request,
) -> ImportedFileOut:
    """Load NSE's corporate actions CSV for equities as downloaded. Each bonus and split for an
    instrument AlphaPulse keeps is stored unless Upstox or an earlier file already states it
    with the same ratio; dividends and other purposes are counted. All of it loads or none of
    it does.
    """
    store: RawStore = request.app.state.raw_store
    try:
        imported = import_nse_file(db, store, file_name=file_name, content=content, now=now)
    except NseFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    upload = imported.file
    return ImportedFileOut(
        **_file_out(upload, db.get_one(RawArtifact, upload.raw_artifact_id)),
        disputes=_disputes_out(db, list(imported.disputes)),
    )


@router.get("/files")
def list_files(
    db: Db, limit: Annotated[int, Query(ge=1, le=100)] = FILE_LIMIT
) -> list[ActionFileOut]:
    """The files uploaded, newest first, each with what it held and its problem lines."""
    rows = db.execute(
        select(ActionFile, RawArtifact)
        .join(RawArtifact)
        .order_by(ActionFile.uploaded_at.desc(), ActionFile.id.desc())
        .limit(limit)
    )
    return [ActionFileOut(**_file_out(row, artifact)) for row, artifact in rows]


@router.get("/disputes")
def list_disputes(db: Db) -> list[DisputeOut]:
    """Every bonus or split whose sources disagree on its ex-date or ratio, by instrument. A
    disputed action adjusts no EPS.
    """
    ids = db.scalars(
        union(
            select(ListedActionSnapshot.instrument_id).where(
                ListedActionSnapshot.kind.in_(share_actions.SHARE_KINDS)
            ),
            select(FiledAction.instrument_id),
        )
    ).all()
    disputes = [
        dispute for company in share_actions.read(db, ids).values() for dispute in company.disputes
    ]
    return _disputes_out(db, disputes)
