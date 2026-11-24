"""What the System screen reads about jobs, the market calendar, raw downloads and the audit log,
plus the two writes it needs: asking the worker for a run, and entering a calendar day by hand.
This process never runs a job.
"""

import re
from collections.abc import Iterator, Mapping
from datetime import date, datetime, time
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import AfterValidator, BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.clock import IST, Clock
from alphapulse.jobs.ledger import request_run
from alphapulse.jobs.registry import JOBS
from alphapulse.logs import redact, redact_mapping
from alphapulse.market_calendar import Holiday, MarketSession, SpecialSession
from alphapulse.market_calendar_store import delete_market_day, load_calendar, set_market_day
from alphapulse.models import AuditLog, JobRun, MarketCalendarYear, MarketDay, RawArtifact
from alphapulse.models.enums import JobStatus, JobTrigger, MarketDayKind, Source
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore


def _in_ist(at: datetime) -> datetime:
    return at.astimezone(IST)


# Every instant leaves the API in IST, whatever zone the database session returned it in.
IstDatetime = Annotated[datetime, AfterValidator(_in_ist)]


class JobRunOut(BaseModel):
    id: int
    job_name: str
    trigger: JobTrigger
    status: JobStatus
    scheduled_for: IstDatetime | None
    requested_at: IstDatetime
    started_at: IstDatetime | None
    finished_at: IstDatetime | None
    duration_seconds: float | None
    rows_changed: int | None
    # Why the run failed or was skipped.
    error: str | None

    @classmethod
    def of(cls, run: JobRun) -> Self:
        duration = None
        if run.started_at and run.finished_at:
            duration = (run.finished_at - run.started_at).total_seconds()
        return cls(
            id=run.id,
            job_name=run.job_name,
            trigger=run.trigger,
            status=run.status,
            scheduled_for=run.scheduled_for,
            requested_at=run.requested_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            duration_seconds=duration,
            rows_changed=run.rows_changed,
            error=run.error,
        )


class JobOut(BaseModel):
    name: str
    description: str
    schedule: str = Field(description="Crontab line, read in the timezone below.")
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    trading_days_only: bool
    catch_up_seconds: float | None
    next_run_at: IstDatetime | None
    last_run: JobRunOut | None = Field(description="The latest run that is not still waiting.")
    last_succeeded_at: IstDatetime | None
    pending_run_id: int | None = Field(description="A requested run the worker has not claimed.")


class JobRunPage(BaseModel):
    runs: list[JobRunOut]
    next_before: int | None = Field(description="Pass as `before` to get the next older page.")


class SessionOut(BaseModel):
    day: date
    opens_at: IstDatetime
    closes_at: IstDatetime
    special: str | None

    @classmethod
    def of(cls, session: MarketSession) -> Self:
        return cls(
            day=session.day,
            opens_at=session.opens_at,
            closes_at=session.closes_at,
            special=session.special,
        )


class HolidayListOut(BaseModel):
    year: int
    loaded: bool
    source: Source | None
    fetched_at: IstDatetime | None


class MarketDayOut(BaseModel):
    day: date
    kind: MarketDayKind
    description: str
    opens_at: IstDatetime | None
    closes_at: IstDatetime | None
    source: Source
    fetched_at: IstDatetime

    @classmethod
    def of(cls, row: MarketDay) -> Self:
        return cls(
            day=row.day,
            kind=row.kind,
            description=row.description,
            opens_at=row.opens_at,
            closes_at=row.closes_at,
            source=row.source,
            fetched_at=row.fetched_at,
        )


class CalendarStatus(BaseModel):
    today: date = Field(description="Today's date in IST.")
    is_trading_day: bool
    market_open: bool
    today_session: SessionOut | None
    next_session: SessionOut = Field(description="The session in progress, or the next to open.")
    previous_trading_day: date
    holiday_lists: list[HolidayListOut]
    days: list[MarketDayOut] = Field(
        description="Every holiday and special session in the years of `holiday_lists`, by day."
    )
    warnings: list[str]


class MarketDayIn(BaseModel):
    kind: MarketDayKind
    description: str = Field(min_length=1)
    opens: time | None = Field(None, description="IST. Set for a special session only.")
    closes: time | None = Field(None, description="IST. Set for a special session only.")

    @model_validator(mode="after")
    def times_match_kind(self) -> Self:
        timed = self.opens is not None and self.closes is not None
        if (self.kind is MarketDayKind.SPECIAL_SESSION) != timed:
            raise ValueError("a special session needs opens and closes; a holiday has neither")
        if self.opens and self.closes and self.closes <= self.opens:
            raise ValueError("closes must be after opens")
        return self


# The only files sent as their exact bytes, by source and media type, with the extension their
# download gets: the World Bank's workbook and AMFI's market-cap list. They are public files
# that hold no secrets and that text would garble. Any other file, a broker's workbook and
# AMFI's NAV text included, is shown as redacted text.
_DOWNLOADS: Mapping[tuple[Source, str], str] = {
    (Source.WORLD_BANK, XLSX_MEDIA_TYPE): ".xlsx",
    (Source.AMFI, XLSX_MEDIA_TYPE): ".xlsx",
}


def _media_type(artifact: RawArtifact) -> str:
    return artifact.content_type.split(";", 1)[0].strip().lower()


def _download_extension(artifact: RawArtifact) -> str | None:
    return _DOWNLOADS.get((artifact.source, _media_type(artifact)))


class RawArtifactOut(BaseModel):
    id: int
    source: Source
    name: str = Field(description="The URL or file name it was fetched as.")
    sha256: str = Field(description="Hash of the stored bytes, before any redaction for display.")
    fetched_at: IstDatetime = Field(description="When this content was first fetched.")
    content_type: str
    size_bytes: int
    exact_bytes: bool = Field(
        description="The content route sends the stored bytes as a download, not redacted text."
    )

    @classmethod
    def of(cls, artifact: RawArtifact) -> Self:
        return cls(
            id=artifact.id,
            source=artifact.source,
            name=artifact.name,
            sha256=artifact.sha256,
            fetched_at=artifact.fetched_at,
            content_type=artifact.content_type,
            size_bytes=artifact.size_bytes,
            exact_bytes=_download_extension(artifact) is not None,
        )


class RawArtifactPage(BaseModel):
    artifacts: list[RawArtifactOut]
    next_before: int | None = Field(description="Pass as `before` to get the next older page.")


class AuditEntryOut(BaseModel):
    id: int
    occurred_at: IstDatetime
    actor: str = Field(description="`user` for a change made in the UI, or the job or command.")
    action: str
    entity_type: str
    entity_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None

    @classmethod
    def of(cls, entry: AuditLog) -> Self:
        # The values are settings and labels, never secrets; the log redaction is a guard.
        return cls(
            id=entry.id,
            occurred_at=entry.occurred_at,
            actor=entry.actor,
            action=entry.action,
            entity_type=entry.entity_type,
            entity_id=entry.entity_id,
            before=None if entry.before is None else redact_mapping(entry.before),
            after=None if entry.after is None else redact_mapping(entry.after),
        )


class AuditPage(BaseModel):
    entries: list[AuditEntryOut] = Field(description="Newest first.")
    next_before: int | None = Field(description="Pass as `before` to get the next older page.")
    entity_types: list[str] = Field(description="Every entity type in the log, to filter by.")


def database(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


def current_time(request: Request) -> datetime:
    clock: Clock = request.app.state.clock
    return clock()


def known_job(name: str) -> str:
    if name not in JOBS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no job named {name!r}")
    return name


Db = Annotated[Session, Depends(database)]
Now = Annotated[datetime, Depends(current_time)]
JobName = Annotated[str, Depends(known_job)]

router = APIRouter(prefix="/api")
# Raw downloads and the audit log hold his book: Groww's holdings as sent, the trade exports,
# the requests made for held names and every ledger edit. api.py puts them behind the
# portfolio lock.
records_router = APIRouter(prefix="/api")


@router.get("/jobs", tags=["jobs"])
def list_jobs(db: Db, now: Now) -> list[JobOut]:
    calendar = load_calendar(db)
    last_runs = {
        run.job_name: run
        for run in db.scalars(
            select(JobRun)
            .where(JobRun.status != JobStatus.PENDING)
            .ext(distinct_on(JobRun.job_name))
            .order_by(JobRun.job_name, JobRun.id.desc())
        )
    }
    last_successes = {
        name: finished_at
        for name, finished_at in db.execute(
            select(JobRun.job_name, JobRun.finished_at)
            .where(JobRun.status == JobStatus.SUCCEEDED)
            .ext(distinct_on(JobRun.job_name))
            .order_by(JobRun.job_name, JobRun.id.desc())
        )
    }
    pending = {
        name: run_id
        for name, run_id in db.execute(
            select(JobRun.job_name, JobRun.id).where(JobRun.status == JobStatus.PENDING)
        )
    }
    return [
        JobOut(
            name=job.name,
            description=job.description,
            schedule=job.schedule,
            trading_days_only=job.trading_days_only,
            catch_up_seconds=job.catch_up.total_seconds() if job.catch_up else None,
            next_run_at=job.next_slot(now, calendar),
            last_run=JobRunOut.of(last_runs[job.name]) if job.name in last_runs else None,
            last_succeeded_at=last_successes.get(job.name),
            pending_run_id=pending.get(job.name),
        )
        for job in JOBS.values()
    ]


@router.get("/jobs/{name}/runs", tags=["jobs"])
def list_runs(
    name: JobName,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(description="Only runs with a smaller id.")] = None,
) -> JobRunPage:
    statement = select(JobRun).where(JobRun.job_name == name)
    if before is not None:
        statement = statement.where(JobRun.id < before)
    runs = list(db.scalars(statement.order_by(JobRun.id.desc()).limit(limit + 1)))
    page = runs[:limit]
    return JobRunPage(
        runs=[JobRunOut.of(run) for run in page],
        next_before=page[-1].id if len(runs) > limit else None,
    )


@router.post("/jobs/{name}/runs", status_code=status.HTTP_202_ACCEPTED, tags=["jobs"])
def request_job_run(name: JobName, db: Db, now: Now) -> JobRunOut:
    """Ask the worker to run the job now. A request already waiting is returned instead."""
    run_id = request_run(db, name, now)
    db.commit()
    return JobRunOut.of(db.get_one(JobRun, run_id))


@router.get("/calendar", tags=["calendar"])
def calendar_status(db: Db, now: Now) -> CalendarStatus:
    today = now.astimezone(IST).date()
    calendar = load_calendar(db)
    today_session = calendar.session(today)
    loaded = {row.year: row for row in db.scalars(select(MarketCalendarYear))}
    years = [today.year, today.year + 1]
    missing = calendar.years_missing_holidays(today)
    days = db.scalars(
        select(MarketDay)
        .where(MarketDay.day >= date(years[0], 1, 1), MarketDay.day <= date(years[-1], 12, 31))
        .order_by(MarketDay.day)
    )
    return CalendarStatus(
        today=today,
        is_trading_day=today_session is not None,
        market_open=calendar.is_open(now),
        today_session=SessionOut.of(today_session) if today_session else None,
        next_session=SessionOut.of(calendar.next_session(now)),
        previous_trading_day=calendar.previous_trading_day(today),
        holiday_lists=[
            HolidayListOut(
                year=year,
                loaded=year in loaded,
                source=loaded[year].source if year in loaded else None,
                fetched_at=loaded[year].fetched_at if year in loaded else None,
            )
            for year in years
        ],
        days=[MarketDayOut.of(row) for row in days],
        warnings=[
            f"No holiday list is loaded for {year}. Until one is imported, every weekday "
            "counts as a trading day."
            for year in missing
        ],
    )


@router.put("/calendar/days/{day}", tags=["calendar"])
def enter_market_day(day: date, entry: MarketDayIn, db: Db, now: Now) -> MarketDayOut:
    """Enter a holiday or special session by hand. It wins over any imported list."""
    if entry.opens and entry.closes:
        opens_at = datetime.combine(day, entry.opens, IST)
        closes_at = datetime.combine(day, entry.closes, IST)
        set_market_day(db, SpecialSession(day, entry.description, opens_at, closes_at), now)
    else:
        set_market_day(db, Holiday(day, entry.description), now)
    db.commit()
    return MarketDayOut.of(db.get_one(MarketDay, day))


@router.delete("/calendar/days/{day}", status_code=status.HTTP_204_NO_CONTENT, tags=["calendar"])
def remove_market_day(day: date, db: Db) -> Response:
    if not delete_market_day(db, day):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no calendar entry for {day}")
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@records_router.get("/raw-artifacts", tags=["raw data"])
def list_raw_artifacts(
    db: Db,
    source: Source | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(description="Only artifacts with a smaller id.")] = None,
) -> RawArtifactPage:
    statement = select(RawArtifact)
    if source is not None:
        statement = statement.where(RawArtifact.source == source)
    if before is not None:
        statement = statement.where(RawArtifact.id < before)
    artifacts = list(db.scalars(statement.order_by(RawArtifact.id.desc()).limit(limit + 1)))
    page = artifacts[:limit]
    return RawArtifactPage(
        artifacts=[RawArtifactOut.of(artifact) for artifact in page],
        next_before=page[-1].id if len(artifacts) > limit else None,
    )


def _artifact(db: Session, artifact_id: int) -> RawArtifact:
    artifact = db.get(RawArtifact, artifact_id)
    if artifact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no raw artifact {artifact_id}")
    return artifact


@records_router.get("/raw-artifacts/{artifact_id}", tags=["raw data"])
def get_raw_artifact(artifact_id: int, db: Db) -> RawArtifactOut:
    return RawArtifactOut.of(_artifact(db, artifact_id))


def _download_name(artifact: RawArtifact, extension: str) -> str:
    """The last part of the file's URL, in characters every browser keeps."""
    last = urlsplit(artifact.name).path.rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", last).lstrip(".").removesuffix(extension)
    return f"{name or f'raw-artifact-{artifact.id}'}{extension}"


@records_router.get(
    "/raw-artifacts/{artifact_id}/content",
    tags=["raw data"],
    response_class=PlainTextResponse,
    responses={
        200: {
            "content": {
                "text/plain": {},
                XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}},
            },
            "description": "The file as text with known secret shapes redacted, or a World Bank "
            "or AMFI workbook as its exact bytes, to download.",
        }
    },
)
def raw_artifact_content(artifact_id: int, db: Db, request: Request) -> Response:
    """The stored file as text with known secret shapes redacted, as the raw data viewer shows.
    A World Bank or AMFI workbook comes back as the exact bytes stored, as an attachment.
    """
    artifact = _artifact(db, artifact_id)
    store: RawStore = request.app.state.raw_store
    try:
        content = store.read(artifact.sha256)
    except FileNotFoundError:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"raw artifact {artifact_id} is recorded but its file is missing from the raw data "
            "directory",
        ) from None
    headers = {"X-Raw-SHA256": artifact.sha256}
    extension = _download_extension(artifact)
    if extension is not None:
        name = _download_name(artifact, extension)
        disposition = {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(content, media_type=_media_type(artifact), headers=headers | disposition)
    return PlainTextResponse(redact(content.decode("utf-8", errors="replace")), headers=headers)


@records_router.get("/audit-log", tags=["audit"])
def list_audit_log(
    db: Db,
    entity_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(description="Only entries with a smaller id.")] = None,
) -> AuditPage:
    statement = select(AuditLog)
    if entity_type is not None:
        statement = statement.where(AuditLog.entity_type == entity_type)
    if before is not None:
        statement = statement.where(AuditLog.id < before)
    entries = list(db.scalars(statement.order_by(AuditLog.id.desc()).limit(limit + 1)))
    page = entries[:limit]
    types = select(AuditLog.entity_type).group_by(AuditLog.entity_type)
    return AuditPage(
        entries=[AuditEntryOut.of(entry) for entry in page],
        next_before=page[-1].id if len(entries) > limit else None,
        entity_types=list(db.scalars(types.order_by(AuditLog.entity_type))),
    )
