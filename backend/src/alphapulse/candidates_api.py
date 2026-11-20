"""What Research → Candidates reads and changes: the board, one company's thesis and context,
and Kushagra's decision on it.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from alphapulse.candidates import board, decisions
from alphapulse.candidates.board import BoardState, NotInUniverseError
from alphapulse.candidates.decisions import DecisionRefusedError, InvalidDecisionError, ThesisText
from alphapulse.http_body import problems
from alphapulse.models import Candidate, Instrument
from alphapulse.models.enums import CandidateState, SectorStage
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.screen.funnel import STEP_NAMES, ScreenStep
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/candidates", tags=["candidates"])

# Longer than any field may be after trimming, so a refusal can say how long it was.
LongText = Annotated[str, StringConstraints(max_length=8000)]


class RunRefOut(BaseModel):
    id: int
    taken_at: IstDatetime


class BoardRowOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    state: BoardState
    on_shortlist: bool = Field(description="On the shortlist of the board's run.")
    run_id: int | None = Field(description="The run research started from. Null when screened.")
    started_at: IstDatetime | None
    changed_at: IstDatetime | None = Field(
        description="The last change of its state, reject reason or thesis. Null when screened."
    )
    reject_reason: str | None


class BoardGroupOut(BaseModel):
    state: BoardState
    rows: list[BoardRowOut]


class BoardOut(BaseModel):
    run: RunRefOut | None = Field(
        description="The run whose shortlist gives the screened names. Null with no run."
    )
    groups: list[BoardGroupOut] = Field(description="Every state, in the board's order.")


class ThesisOut(BaseModel):
    why_company: str | None
    why_now: str | None
    must_go_right: str | None
    proves_wrong: str | None
    exit_triggers: str | None


class CandidateOut(BaseModel):
    isin: str
    state: CandidateState
    run_id: int | None
    started_at: IstDatetime
    changed_at: IstDatetime
    reject_reason: str | None


class SectorReadingOut(BaseModel):
    run: RunRefOut
    composite: Exact | None
    stage: SectorStage | None
    stage_detail: str | None = Field(description="Why there is no stage.")
    early: bool


class CompanyScoreOut(BaseModel):
    at: IstDatetime
    member: bool = Field(description="A Nifty 500 member in its sector now.")
    composite: Exact | None
    partial: bool
    rank: int | None = Field(description="1 the highest composite in the sector.")
    ranked: int = Field(description="Members of the sector with a composite.")


class ScreenNowOut(BaseModel):
    run: RunRefOut
    passes: bool = Field(description="On the run's shortlist under the settings in force.")
    dropped_at: ScreenStep | None
    step_name: str | None
    reason: str | None


class CandidateDetailOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    state: BoardState | None = Field(
        description="Null when it is neither being researched nor on the newest shortlist."
    )
    candidate: CandidateOut | None
    thesis: ThesisOut | None
    thesis_updated_at: IstDatetime | None
    sector_newest: SectorReadingOut | None = Field(
        description="Its sector in the newest run. Null with no run."
    )
    sector_started: SectorReadingOut | None = Field(
        description="Its sector in the run research started from."
    )
    score: CompanyScoreOut = Field(description="Its company score in its sector now.")
    screen: ScreenNowOut | None = Field(
        description="Where it stands in the newest run's screen. Null with no run."
    )


class StartResearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    isin: Annotated[str, StringConstraints(max_length=12)]
    run_id: int | None = Field(default=None, description="The newest run when not given.")


class CandidateStateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: CandidateState
    reason: Annotated[str, StringConstraints(max_length=2000)] | None = Field(
        default=None, description="Needed to reject: trimmed, 1 to 500 characters."
    )


class ThesisIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    why_company: LongText = ""
    why_now: LongText = ""
    must_go_right: LongText = ""
    proves_wrong: LongText = ""
    exit_triggers: LongText = ""


def _run_out(run: board.RunRef) -> RunRefOut:
    return RunRefOut(id=run.id, taken_at=run.taken_at)


def _candidate_out(isin: str, row: Candidate) -> CandidateOut:
    return CandidateOut(
        isin=isin,
        state=row.state,
        run_id=row.run_id,
        started_at=row.started_at,
        changed_at=row.changed_at,
        reject_reason=row.reject_reason,
    )


def _reading_out(reading: board.SectorReading | None) -> SectorReadingOut | None:
    if reading is None:
        return None
    return SectorReadingOut(
        run=_run_out(reading.run),
        composite=reading.composite,
        stage=reading.stage,
        stage_detail=reading.stage_detail,
        early=reading.early,
    )


def _instrument(db: Db, isin: str) -> Instrument:
    found = db.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    return found


def _decided(db: Db, instrument: Instrument) -> CandidateOut:
    db.commit()
    row = db.scalars(select(Candidate).where(Candidate.instrument_id == instrument.id)).one()
    return _candidate_out(instrument.isin, row)


@router.get("", responses=problems(404))
def get_board(db: Db, run_id: Annotated[int | None, Query()] = None) -> BoardOut:
    """Every company being researched, and the names on a run's shortlist not started yet
    (the newest run unless `run_id` is given), grouped by state.
    """
    try:
        found = board.board(db, run_id)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    grouped: dict[BoardState, list[BoardRowOut]] = {state: [] for state in BoardState}
    for row in found.rows:
        company, candidate = row.company, row.candidate
        grouped[row.state].append(
            BoardRowOut(
                isin=company.isin,
                symbol=company.symbol,
                name=company.name,
                sector_code=company.sector_code,
                sector_name=company.sector_name,
                state=row.state,
                on_shortlist=row.on_shortlist,
                run_id=None if candidate is None else candidate.run_id,
                started_at=None if candidate is None else candidate.started_at,
                changed_at=None if candidate is None else candidate.changed_at,
                reject_reason=None if candidate is None else candidate.reject_reason,
            )
        )
    return BoardOut(
        run=None if found.run is None else _run_out(found.run),
        groups=[BoardGroupOut(state=state, rows=rows) for state, rows in grouped.items()],
    )


@router.post("", responses=problems(404, 409, 422))
def start_research(body: StartResearchIn, db: Db, now: Now) -> CandidateOut:
    """Start research on a company in the Nifty 500 list. Starting one already being
    researched changes nothing.
    """
    instrument = _instrument(db, body.isin)
    try:
        decisions.start_research(db, instrument, body.run_id, now=now)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except DecisionRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except InvalidDecisionError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    return _decided(db, instrument)


@router.put("/{isin}/state", responses=problems(404, 409, 422))
def set_state(isin: str, body: CandidateStateIn, db: Db, now: Now) -> CandidateOut:
    """Move a company being researched to another state. Rejecting needs a reason; making it a
    candidate needs why this company, why now and what would prove the thesis wrong. The same
    state and reason again change nothing.
    """
    instrument = _instrument(db, isin)
    try:
        decisions.move(db, instrument, body.state, body.reason, now=now)
    except DecisionRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except InvalidDecisionError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    return _decided(db, instrument)


@router.put("/{isin}/thesis", responses=problems(404, 409, 422))
def set_thesis(isin: str, body: ThesisIn, db: Db, now: Now) -> ThesisOut:
    """Replace the thesis of a company being researched, each field trimmed, up to 2,000
    characters, and empty when blank. The same thesis again changes nothing.
    """
    instrument = _instrument(db, isin)
    try:
        text = ThesisText.parse(body.model_dump())
        decisions.write_thesis(db, instrument, text, now=now)
    except DecisionRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except InvalidDecisionError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return ThesisOut(**text.as_json())


@router.get("/{isin}", responses=problems(404))
def get_candidate(isin: str, db: Db, now: Now) -> CandidateDetailOut:
    """One company's state, thesis and the context beside it, read now."""
    instrument = _instrument(db, isin)
    try:
        found = board.detail(db, instrument, now=now)
    except NotInUniverseError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    company, screen = found.company, found.screen
    return CandidateDetailOut(
        isin=company.isin,
        symbol=company.symbol,
        name=company.name,
        sector_code=company.sector_code,
        sector_name=company.sector_name,
        state=found.state,
        candidate=None
        if found.candidate is None
        else _candidate_out(company.isin, found.candidate),
        thesis=None if found.thesis is None else ThesisOut(**found.thesis.as_json()),
        thesis_updated_at=found.thesis_updated_at,
        sector_newest=_reading_out(found.newest),
        sector_started=_reading_out(found.started),
        score=CompanyScoreOut(
            at=found.score.at,
            member=found.score.member,
            composite=found.score.composite,
            partial=found.score.partial,
            rank=found.score.rank,
            ranked=found.score.ranked,
        ),
        screen=None
        if screen is None
        else ScreenNowOut(
            run=_run_out(screen.run),
            passes=screen.dropped_at is None,
            dropped_at=screen.dropped_at,
            step_name=None if screen.dropped_at is None else STEP_NAMES[screen.dropped_at],
            reason=screen.reason,
        ),
    )
