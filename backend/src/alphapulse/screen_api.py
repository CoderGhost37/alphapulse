"""What Research → Screen reads and changes: the universe screen for a research run, steps 1 to
4 computed when read, and its liquidity floors.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, StringConstraints

from alphapulse.http_body import problems
from alphapulse.scoring.allocation import AllocationMode
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.screen import funnel
from alphapulse.screen.funnel import Bucket, Held, InvalidScreenSettingsError, ScreenStep
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api/screen", tags=["screen"])

# Crore of rupees, a composite or a percent, sent as text, never a float.
Exact = Annotated[Decimal, PlainSerializer(lambda value: f"{value:f}", return_type=str)]


class ScreenSettingsOut(BaseModel):
    large_mid_floor: str = Field(
        description="Least median daily traded value for large and mid caps, whole crore as text."
    )
    small_floor: str = Field(
        description="Least median daily traded value for small caps, whole crore as text."
    )


FloorText = Annotated[str, StringConstraints(max_length=10)]


class ScreenSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    large_mid_floor: FloorText = Field(description="A whole number of crore from 1 to 1000.")
    small_floor: FloorText = Field(description="A whole number of crore from 1 to 1000.")


class ScreenAllocationOut(BaseModel):
    mode: AllocationMode = Field(description="Decides which sectors step 2 keeps.")
    top_n: int = Field(
        description="Sectors in the top N by composite let small caps through step 3, in "
        "either mode."
    )


class ScreenCapListOut(BaseModel):
    period_end: date = Field(description="The last day of the six months the list covers.")
    captured_at: IstDatetime


class ScreenSectorOut(BaseModel):
    sector_code: str
    sector_name: str
    composite: Exact | None
    rank: int | None = Field(description="By composite, 1 the highest. Null without one.")
    early: bool
    held_as: Held | None = Field(
        description="Why the allocation holds it, or null when it gives the sector no weight."
    )
    weight: Exact | None = Field(description="The allocation's weight, percent, 2 places.")
    small_caps: bool = Field(
        description="In the top N by composite or early, so its small caps can pass step 3."
    )
    detail: str | None = Field(description="Why the sector is not held.")


class ScreenStepOut(BaseModel):
    step: ScreenStep
    name: str
    built: bool
    entered: int
    dropped: int | None = Field(description="Null for a step not built yet.")
    passed: int | None = Field(description="Null for a step not built yet.")
    needs: str | None = Field(description="What a step not built yet needs.")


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
    dropped_at: ScreenStep | None = Field(description="Null when it passed every built step.")
    reason: str | None = Field(description="Why it dropped, with the numbers.")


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
    names: list[ScreenNameOut] = Field(
        description="Every member on the run's date, by sector in the funnel's order, then name."
    )


def _settings_out(settings: funnel.ScreenSettings) -> ScreenSettingsOut:
    return ScreenSettingsOut(
        large_mid_floor=str(settings.large_mid_floor), small_floor=str(settings.small_floor)
    )


@router.get("/runs/{run_id}", responses=problems(404))
def get_screen(run_id: int, db: Db) -> ScreenOut:
    """The universe screen for a research run, under the settings in force when read."""
    try:
        found = funnel.screen_run(db, run_id)
    except RunNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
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
            )
            for sector in found.sectors
        ],
        steps=[
            ScreenStepOut(
                step=step.step,
                name=funnel.STEP_NAMES[step.step],
                built=step.built,
                entered=step.entered,
                dropped=step.dropped,
                passed=step.passed,
                needs=step.needs,
            )
            for step in found.steps
        ],
        names=[
            ScreenNameOut(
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
            )
            for name in found.names
        ],
    )


@router.get("/settings")
def get_screen_settings(db: Db) -> ScreenSettingsOut:
    return _settings_out(funnel.screen_settings(db))


@router.put("/settings", responses=problems(422))
def set_screen_settings(body: ScreenSettingsIn, db: Db, now: Now) -> ScreenSettingsOut:
    """Replace the liquidity floors. Every run's screen uses the floors in force when read. The
    same floors again change nothing.
    """
    try:
        settings = funnel.ScreenSettings.parse(
            large_mid_floor=body.large_mid_floor, small_floor=body.small_floor
        )
    except InvalidScreenSettingsError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    funnel.set_screen_settings(db, settings, now=now)
    db.commit()
    return _settings_out(settings)
