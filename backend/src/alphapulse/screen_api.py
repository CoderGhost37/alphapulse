"""What Research → Screen reads and changes: the universe screen for a research run, computed
when read, its settings and the auditor concerns set by hand.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StrictBool, StringConstraints
from sqlalchemy import select

from alphapulse.http_body import problems
from alphapulse.models import Candidate, Instrument
from alphapulse.models.enums import CandidateState
from alphapulse.scoring.allocation import AllocationMode, NoCandidate, Unfielded
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.screen import funnel, gates
from alphapulse.screen.funnel import Bucket, Held, InvalidScreenSettingsError, ScreenStep
from alphapulse.screen.gates import Gate, GateOutcome, InvalidConcernError
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe.sectors import SECTORS

router = APIRouter(prefix="/api/screen", tags=["screen"])

# Crore of rupees, a composite or a percent, sent as text, never a float.
Exact = Annotated[Decimal, PlainSerializer(lambda value: f"{value:f}", return_type=str)]
_SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class LeverageLimitOut(BaseModel):
    sector_code: str
    sector_name: str
    limit: str = Field(description="Total liabilities to equity, as text.")


class ScreenSettingsOut(BaseModel):
    large_mid_floor: str = Field(
        description="Least median daily traded value for large and mid caps, whole crore as text."
    )
    small_floor: str = Field(
        description="Least median daily traded value for small caps, whole crore as text."
    )
    negative_ocf_gate: bool = Field(description="Whether the negative cash flow gate drops names.")
    negative_ocf_years: str = Field(
        description="Negative operating cash flow years, of the last 5 stored, that drop a name."
    )
    leverage_gate: bool = Field(description="Whether the leverage gate drops names.")
    leverage_limits: list[LeverageLimitOut] = Field(
        description="Each non-financial sector's limit on total liabilities to equity."
    )
    top_k: str = Field(description="Names kept per sector at step 6, as text.")


ShortText = Annotated[str, StringConstraints(max_length=10)]


class LeverageLimitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_code: Annotated[str, StringConstraints(max_length=40)]
    limit: ShortText = Field(description="From 0.1 to 100 with at most 2 decimal places.")


class ScreenSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    large_mid_floor: ShortText = Field(description="A whole number of crore from 1 to 1000.")
    small_floor: ShortText = Field(description="A whole number of crore from 1 to 1000.")
    negative_ocf_gate: StrictBool
    negative_ocf_years: ShortText = Field(description="A whole number from 1 to 5.")
    leverage_gate: StrictBool
    leverage_limits: list[LeverageLimitIn] = Field(
        max_length=len(SECTORS), description="One per non-financial sector."
    )
    top_k: ShortText = Field(description="A whole number from 1 to 20.")


class ScreenAllocationOut(BaseModel):
    mode: AllocationMode = Field(description="Decides which sectors step 2 keeps.")
    top_n: int = Field(
        description="Sectors in the top N by composite let small caps through step 3, in "
        "either mode."
    )


class ScreenCapListOut(BaseModel):
    period_end: date = Field(description="The last day of the six months the list covers.")
    captured_at: IstDatetime


class NoCandidateOut(BaseModel):
    reason: NoCandidate = Field(
        description="no_company_score: no member can have a company score; none_passed: no "
        "member passed every step of the screen in this run."
    )
    detail: str = Field(description='Why, a clause in lower case read after "no weight: ".')


def no_candidate_out(found: Unfielded | None) -> NoCandidateOut | None:
    return None if found is None else NoCandidateOut(reason=found.reason, detail=found.detail)


class ScreenSectorOut(BaseModel):
    sector_code: str
    sector_name: str
    composite: Exact | None
    rank: int | None = Field(description="By composite, 1 the highest. Null without one.")
    early: bool
    held_as: Held | None = Field(
        description="Why the allocation selects it, or null when it does not."
    )
    weight: Exact | None = Field(
        description="The allocation's weight, percent, 2 places. 0.00 for a sector that "
        "cannot field a candidate in concentrated mode."
    )
    small_caps: bool = Field(
        description="In the top N by composite or early, so its small caps can pass step 3."
    )
    detail: str | None = Field(description="Why the sector is not held.")
    no_candidate: NoCandidateOut | None = Field(
        description="Set when the sector is held but no name in it reached the shortlist."
    )


class ScreenStepOut(BaseModel):
    step: ScreenStep
    name: str
    entered: int
    dropped: int
    passed: int


class ScreenGateOut(BaseModel):
    gate: Gate
    name: str
    applied: bool = Field(description="Whether the gate can drop a name now.")
    detail: str = Field(description="What the gate does under the settings in force.")


class GateCheckOut(BaseModel):
    gate: Gate
    outcome: GateOutcome = Field(
        description="`not_judged` passes with a note: the data to judge is missing."
    )
    detail: str


class AuditorConcernOut(BaseModel):
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    reason: str
    set_at: IstDatetime


class AuditorConcernIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(max_length=2000)] = Field(
        description="Trimmed, 1 to 500 characters."
    )


class ScreenNameOut(BaseModel):
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    bucket: Bucket = Field(description="From the AMFI list in use at the run's moment.")
    amfi_rank: int | None
    traded_value: Exact | None = Field(
        description="Median daily close times volume over the last 20 sessions, crore, exact. "
        "Null with fewer than 20 sessions in the 40 days to the run's date."
    )
    sessions: int = Field(description="Daily bars in that window, counting at most 20.")
    last_session: date | None = Field(description="The newest of those bars.")
    dropped_at: ScreenStep | None = Field(description="Null when it is on the shortlist.")
    reason: str | None = Field(description="Why it dropped, with the numbers.")
    gates: list[GateCheckOut] = Field(description="Each gate's verdict, once it reached step 5.")
    composite: Exact | None = Field(
        description="Company score against its whole sector at the run's moment, once it "
        "reached step 6."
    )
    partial: bool = Field(description="The company lacks a Z that others in its sector have.")
    sector_rank: int | None = Field(description="1 the highest composite in the sector.")
    sector_ranked: int | None = Field(description="Members of the sector with a composite.")
    candidate_state: CandidateState | None = Field(
        description="Where research on it stands. Null when research has not started."
    )


class ScreenOut(BaseModel):
    run_id: int
    taken_at: IstDatetime
    day: date = Field(description="The run's IST date: membership and liquidity end on it.")
    allocation: ScreenAllocationOut = Field(
        description="The allocation settings in force when read."
    )
    settings: ScreenSettingsOut = Field(description="The screen settings in force when read.")
    cap_list: ScreenCapListOut | None = Field(
        description="The AMFI list in use at the run's moment, or null when none was loaded."
    )
    sectors: list[ScreenSectorOut] = Field(description="Every sector, in the funnel's order.")
    steps: list[ScreenStepOut] = Field(description="All six steps, in order.")
    gates: list[ScreenGateOut] = Field(description="The quality gates of step 5.")
    auditor_concerns: list[AuditorConcernOut] = Field(description="Every concern set now.")
    names: list[ScreenNameOut] = Field(
        description="Every member on the run's date, by sector in the funnel's order, then name."
    )


def _settings_out(settings: funnel.ScreenSettings) -> ScreenSettingsOut:
    return ScreenSettingsOut(
        large_mid_floor=str(settings.large_mid_floor),
        small_floor=str(settings.small_floor),
        negative_ocf_gate=settings.negative_ocf_gate,
        negative_ocf_years=str(settings.negative_ocf_years),
        leverage_gate=settings.leverage_gate,
        leverage_limits=[
            LeverageLimitOut(sector_code=code, sector_name=_SECTOR_NAMES[code], limit=f"{limit:f}")
            for code, limit in settings.leverage_limits.items()
        ],
        top_k=str(settings.top_k),
    )


def _concern_out(concern: gates.Concern) -> AuditorConcernOut:
    return AuditorConcernOut(
        instrument_id=concern.instrument_id,
        isin=concern.isin,
        symbol=concern.symbol,
        name=concern.name,
        reason=concern.reason,
        set_at=concern.set_at,
    )


def _name_out(name: funnel.NameRow, state: CandidateState | None) -> ScreenNameOut:
    company = name.company
    return ScreenNameOut(
        instrument_id=name.instrument_id,
        isin=name.isin,
        symbol=name.symbol,
        name=name.name,
        sector_code=name.sector_code,
        sector_name=name.sector_name,
        bucket=name.bucket,
        amfi_rank=name.amfi_rank,
        traded_value=name.liquidity.median,
        sessions=name.liquidity.sessions,
        last_session=name.liquidity.last_session,
        dropped_at=name.dropped_at,
        reason=name.reason,
        gates=[
            GateCheckOut(gate=check.gate, outcome=check.outcome, detail=check.detail)
            for check in name.gates
        ],
        composite=None if company is None else company.composite,
        partial=company is not None and company.partial,
        sector_rank=None if company is None else company.rank,
        sector_ranked=None if company is None else company.ranked,
        candidate_state=state,
    )


@router.get("/runs/{run_id}", responses=problems(404))
def get_screen(run_id: int, db: Db) -> ScreenOut:
    """The universe screen for a research run, under the settings and auditor concerns in
    force when read.
    """
    try:
        found = funnel.screen_run(db, run_id)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    states = dict(db.execute(select(Candidate.instrument_id, Candidate.state)).all())
    return ScreenOut(
        run_id=found.run_id,
        taken_at=found.taken_at,
        day=found.day,
        allocation=ScreenAllocationOut(mode=found.allocation.mode, top_n=found.allocation.top_n),
        settings=_settings_out(found.settings),
        cap_list=None
        if found.cap_list is None
        else ScreenCapListOut(
            period_end=found.cap_list.period_end, captured_at=found.cap_list.captured_at
        ),
        sectors=[
            ScreenSectorOut(
                sector_code=sector.sector_code,
                sector_name=sector.sector_name,
                composite=sector.composite,
                rank=sector.rank,
                early=sector.early,
                held_as=sector.held_as,
                weight=sector.weight,
                small_caps=sector.small_caps,
                detail=sector.detail,
                no_candidate=no_candidate_out(sector.no_candidate),
            )
            for sector in found.sectors
        ],
        steps=[
            ScreenStepOut(
                step=step.step,
                name=funnel.STEP_NAMES[step.step],
                entered=step.entered,
                dropped=step.dropped,
                passed=step.passed,
            )
            for step in found.steps
        ],
        gates=[
            ScreenGateOut(gate=rule.gate, name=rule.name, applied=rule.applied, detail=rule.detail)
            for rule in found.gates
        ],
        auditor_concerns=[_concern_out(concern) for concern in found.concerns],
        names=[_name_out(name, states.get(name.instrument_id)) for name in found.names],
    )


@router.get("/settings")
def get_screen_settings(db: Db) -> ScreenSettingsOut:
    return _settings_out(funnel.screen_settings(db))


@router.put("/settings", responses=problems(422))
def set_screen_settings(body: ScreenSettingsIn, db: Db, now: Now) -> ScreenSettingsOut:
    """Replace the liquidity floors, the quality gates and K. Every run's screen uses the
    settings in force when read. The same settings again change nothing.
    """
    limits = {limit.sector_code: limit.limit for limit in body.leverage_limits}
    try:
        if len(limits) != len(body.leverage_limits):
            raise InvalidScreenSettingsError("A sector's leverage limit is given twice.")
        settings = funnel.ScreenSettings.parse(
            large_mid_floor=body.large_mid_floor,
            small_floor=body.small_floor,
            negative_ocf_gate=body.negative_ocf_gate,
            negative_ocf_years=body.negative_ocf_years,
            leverage_gate=body.leverage_gate,
            leverage_limits=limits,
            top_k=body.top_k,
        )
    except InvalidScreenSettingsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    funnel.set_screen_settings(db, settings, now=now)
    db.commit()
    return _settings_out(settings)


def _instrument(db: Db, isin: str) -> Instrument:
    found = db.scalars(select(Instrument).where(Instrument.isin == isin)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    return found


@router.put("/auditor-concerns/{isin}", responses=problems(404, 422))
def set_auditor_concern(isin: str, body: AuditorConcernIn, db: Db, now: Now) -> AuditorConcernOut:
    """Set or replace an auditor concern. While it is set, step 5 drops the company in every
    run's screen. The same reason again changes nothing.
    """
    instrument = _instrument(db, isin)
    try:
        gates.set_concern(db, instrument, body.reason, now=now)
    except InvalidConcernError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _concern_out(gates.concerns(db)[instrument.id])


@router.delete(
    "/auditor-concerns/{isin}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problems(404),
)
def clear_auditor_concern(isin: str, db: Db, now: Now) -> Response:
    """Clear an auditor concern. Clearing one that is not set changes nothing."""
    gates.clear_concern(db, _instrument(db, isin), now=now)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
