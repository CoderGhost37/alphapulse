"""An index's P/E, P/B and dividend yield against its own stored history, and the files of
them Kushagra downloads from niftyindices.com and uploads. niftyindices.com's terms forbid
automated collection, so nothing here fetches; every value comes from an uploaded file.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, PlainSerializer
from sqlalchemy import select

from alphapulse.clock import IST
from alphapulse.fund_api import ArtifactRef
from alphapulse.http_body import problems, raw_body
from alphapulse.models import RawArtifact, ValuationUpload
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.valuation.history import (
    STALE_DAYS,
    Missing,
    Reading,
    ValuationFigure,
    figure_history,
    stored_rows,
)
from alphapulse.valuation.importer import import_valuations
from alphapulse.valuation.parsing import NIFTY_50, ValuationFileError

router = APIRouter(prefix="/api/market/valuation", tags=["market"])

# A year of days is about 10 kB, so this leaves room for any real export.
MAX_FILE_BYTES = 1024 * 1024
_csv_body = raw_body("text/csv", MAX_FILE_BYTES)

# Stored to 6 places; they leave as written, without Postgres's padding.
Ratio = Annotated[
    Decimal, PlainSerializer(lambda value: format(value.normalize(), "f"), return_type=str)
]
IndexCode = Annotated[str, Query(min_length=1, max_length=64, description="Defaults to NIFTY 50.")]

FIGURE_NAMES = {
    ValuationFigure.PE: "P/E",
    ValuationFigure.PB: "P/B",
    ValuationFigure.DIV_YIELD: "Dividend yield",
}
FIGURE_UNITS = {
    ValuationFigure.PE: "times",
    ValuationFigure.PB: "times",
    ValuationFigure.DIV_YIELD: "percent",
}
HOW_TO_DOWNLOAD = [
    "Open niftyindices.com in a browser and go to Reports, then Historical Data.",
    "Choose P/E, P/B & Div. Yield values and the index NIFTY 50.",
    "Pick a date range of at most one year, the most the page allows, and search.",
    "Download the table as CSV.",
    "Repeat for each year you want, then upload the files here. Overlapping years are fine.",
]


class ValuationWindowOut(BaseModel):
    key: str = Field(description="`all` for the whole stored history, `10y` or `5y`.")
    years: int | None
    start: date = Field(description="The window's first day: the history's own, or N years back.")
    days: int | None = Field(description="Stored days in the window with this figure.")
    first: date | None = Field(description="The first stored day inside the window.")
    last: date | None
    below: int | None = Field(description="Days in the window with a lower value.")
    equal: int | None = Field(description="Days with the same value, the latest day included.")
    percentile: Ratio | None = Field(
        description="(below + equal / 2) / days * 100, to 2 places, half to even."
    )
    median: Ratio | None
    middle: list[Ratio] = Field(description="The one or two middle values of the window.")
    low: Ratio | None
    high: Ratio | None
    missing: str | None = Field(description="Why the window is not read.")


class ValuationFigureOut(BaseModel):
    figure: ValuationFigure
    name: str
    unit: str
    day: date | None = Field(description="The latest stored day: the value's as-of.")
    value: Ratio | None
    windows: list[ValuationWindowOut] = Field(description="The whole history, then 10 and 5 years.")
    missing: str | None


class ValuationRejectedLineOut(BaseModel):
    line: int = Field(description="The line number in the file, the header's line counted.")
    text: str
    reason: str


class ValuationUploadOut(BaseModel):
    id: int
    index_code: str
    uploaded_at: IstDatetime
    file: ArtifactRef = Field(description="The file as uploaded, unchanged, in the raw store.")
    first_day: date | None
    last_day: date | None
    added: int = Field(description="Days stored for the first time.")
    revised: int = Field(description="Days stored before with other values, now replaced.")
    unchanged: int = Field(description="Days stored before with the same values.")
    rejected: int = Field(description="Lines refused. The first 200 are listed.")
    rejected_lines: list[ValuationRejectedLineOut]


class ValuationUploadedOut(ValuationUploadOut):
    header: list[str] = Field(description="The header row the file was read by.")


class ValuationOut(BaseModel):
    index_code: str
    as_of: IstDatetime = Field(description="When this was read.")
    source: Source
    day: date | None = Field(description="The latest stored day.")
    stale: str | None = Field(description="Set when the latest day is over 7 days old.")
    stored_days: int
    first_day: date | None
    figures: list[ValuationFigureOut] = Field(description="P/E, then P/B, then dividend yield.")
    latest_file: ArtifactRef | None = Field(
        description="The uploaded file the latest day's values come from."
    )
    latest_upload: ValuationUploadOut | None
    how_to_download: list[str] = Field(description="The steps for getting a file by hand.")


def _window(reading: Reading | Missing) -> ValuationWindowOut:
    shown = {"key": reading.window.key, "years": reading.window.years, "start": reading.start}
    if isinstance(reading, Missing):
        return ValuationWindowOut(
            **shown,
            days=None,
            first=None,
            last=None,
            below=None,
            equal=None,
            percentile=None,
            median=None,
            middle=[],
            low=None,
            high=None,
            missing=reading.reason,
        )
    return ValuationWindowOut(
        **shown,
        days=reading.days,
        first=reading.first,
        last=reading.last,
        below=reading.below,
        equal=reading.equal,
        percentile=reading.percentile,
        median=reading.median,
        middle=list(reading.middle),
        low=reading.low,
        high=reading.high,
        missing=None,
    )


def _upload(db: Db, upload: ValuationUpload) -> ValuationUploadOut:
    return ValuationUploadOut(
        id=upload.id,
        index_code=upload.index_code,
        uploaded_at=upload.uploaded_at,
        file=ArtifactRef.of(db.get_one(RawArtifact, upload.raw_artifact_id)),
        first_day=upload.first_day,
        last_day=upload.last_day,
        added=upload.added,
        revised=upload.revised,
        unchanged=upload.unchanged,
        rejected=upload.rejected,
        rejected_lines=[ValuationRejectedLineOut(**line) for line in upload.rejected_lines],
    )


def _uploads(db: Db, index_code: str, limit: int) -> list[ValuationUploadOut]:
    found = db.scalars(
        select(ValuationUpload)
        .where(ValuationUpload.index_code == index_code)
        .order_by(ValuationUpload.uploaded_at.desc(), ValuationUpload.id.desc())
        .limit(limit)
    )
    return [_upload(db, upload) for upload in found]


@router.get("")
def get_valuation(db: Db, now: Now, index: IndexCode = NIFTY_50) -> ValuationOut:
    """The latest stored P/E, P/B and dividend yield, each with its percentile and median over
    the whole stored history and over 10 and 5 years where the history reaches that far.
    """
    index_code = index.strip().upper()
    rows = stored_rows(db, index_code)
    today = now.astimezone(IST).date()
    latest = rows[-1].day if rows else None
    stale = None
    if latest is not None and (today - latest).days > STALE_DAYS:
        stale = (
            f"The latest stored day is {latest:%d %b %Y}, {(today - latest).days} days ago. "
            "Upload this year's file again for the days since."
        )
    figures = []
    for figure in ValuationFigure:
        history = figure_history(figure, rows)
        missing = None
        if not rows:
            missing = f"Upload the {index_code.title()} P/E history from niftyindices.com."
        elif history.value is None:
            missing = f"The file for {latest:%d %b %Y} has no {FIGURE_NAMES[figure]}."
        figures.append(
            ValuationFigureOut(
                figure=figure,
                name=FIGURE_NAMES[figure],
                unit=FIGURE_UNITS[figure],
                day=history.day,
                value=history.value,
                windows=[_window(reading) for reading in history.windows],
                missing=missing,
            )
        )
    uploads = _uploads(db, index_code, 1)
    latest_file = None
    if rows:
        upload = db.get_one(ValuationUpload, rows[-1].upload_id)
        latest_file = ArtifactRef.of(db.get_one(RawArtifact, upload.raw_artifact_id))
    return ValuationOut(
        index_code=index_code,
        as_of=now,
        source=Source.NSE_INDICES,
        day=latest,
        stale=stale,
        stored_days=len(rows),
        first_day=rows[0].day if rows else None,
        figures=figures,
        latest_file=latest_file,
        latest_upload=uploads[0] if uploads else None,
        how_to_download=HOW_TO_DOWNLOAD,
    )


@router.get("/uploads")
def list_uploads(
    db: Db, index: IndexCode = NIFTY_50, limit: Annotated[int, Query(ge=1, le=200)] = 20
) -> list[ValuationUploadOut]:
    """Files uploaded for the index, newest first."""
    return _uploads(db, index.strip().upper(), limit)


@router.post(
    "/uploads",
    status_code=status.HTTP_201_CREATED,
    responses=problems(413, 415, 422),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def upload_valuations(
    content: Annotated[bytes, Depends(_csv_body)],
    file_name: Annotated[str, Query(min_length=1, max_length=255)],
    db: Db,
    now: Now,
    request: Request,
    index: IndexCode = NIFTY_50,
) -> ValuationUploadedOut:
    """Load one P/E, P/B and dividend yield CSV as downloaded from niftyindices.com. Lines that
    cannot be read are refused and listed; the rest load. A file with no readable line loads
    nothing.
    """
    store: RawStore = request.app.state.raw_store
    try:
        result = import_valuations(
            db, store, file_name=file_name, content=content, now=now, index_code=index
        )
    except ValuationFileError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    upload = _upload(db, db.get_one(ValuationUpload, result.upload_id))
    return ValuationUploadedOut(**upload.model_dump(), header=result.parsed.header)
