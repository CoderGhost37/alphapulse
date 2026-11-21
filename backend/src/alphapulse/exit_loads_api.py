"""Exit loads per scheme, typed in by Kushagra from the scheme document: read, entered or
replaced, and cleared. The sell preview reads them.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from alphapulse.http_body import problems
from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.models import Scheme
from alphapulse.models.enums import ExitLoadUnit, SchemePlan
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.tax import exit_loads
from alphapulse.tax.exit_loads import MAX_TIERS, Schedule, Tier

router = APIRouter(prefix="/api/exit-loads", tags=["exit loads"])

PercentText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=20, pattern=r"^\d+(\.\d+)?$")
]
NOT_ENTERED = (
    "No exit load is entered for this scheme. AMFI's files do not carry exit loads, so enter "
    "it from the scheme document; until then the sell preview shows none."
)


class TierIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    within: int = Field(description="Redeemed within this many days or months of allotment.")
    load_percent: PercentText = Field(description="Percent of the redemption value, 4 places.")


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: ExitLoadUnit = Field(description="Days or calendar months, as the document states.")
    tiers: list[TierIn] = Field(
        max_length=MAX_TIERS,
        description="Shortest period first, each load below the one before. Nil after the last.",
    )
    document_url: Annotated[str, StringConstraints(max_length=2000)] = Field(
        description="The scheme document the schedule was read from."
    )
    checked_on: date = Field(description="The day it was entered or checked against the document.")
    note: Annotated[str, StringConstraints(max_length=4000)] | None = Field(
        default=None,
        description="Up to 500 characters, such as a free-units rule, which is shown and not "
        "computed.",
    )

    def schedule(self) -> Schedule:
        return Schedule(
            unit=self.unit,
            tiers=tuple(Tier(t.within, Decimal(t.load_percent)) for t in self.tiers),
            document_url=self.document_url,
            checked_on=self.checked_on,
            note=self.note,
        )


class TierOut(BaseModel):
    within: int
    load_percent: Exact


class ScheduleOut(BaseModel):
    unit: ExitLoadUnit
    tiers: list[TierOut]
    document_url: str
    checked_on: date
    note: str | None
    summary: str = Field(description="The schedule in words.")
    updated_at: IstDatetime | None


class ExitLoadOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    plan: SchemePlan | None
    option: str | None
    schedule: ScheduleOut | None = Field(description="Null when none is entered.")
    not_entered: str | None = Field(description="Why there is none, when none is entered.")


def schedule_out(schedule: Schedule) -> ScheduleOut:
    return ScheduleOut(
        unit=schedule.unit,
        tiers=[TierOut(within=t.within, load_percent=t.load_percent) for t in schedule.tiers],
        document_url=schedule.document_url,
        checked_on=schedule.checked_on,
        note=schedule.note,
        summary=schedule.describe(),
        updated_at=schedule.updated_at,
    )


def _out(scheme: Scheme, schedule: Schedule | None) -> ExitLoadOut:
    return ExitLoadOut(
        amfi_code=scheme.amfi_code,
        name=scheme.name,
        amc=scheme.amc,
        plan=scheme.plan,
        option=scheme.option,
        schedule=None if schedule is None else schedule_out(schedule),
        not_entered=NOT_ENTERED if schedule is None else None,
    )


def _scheme(db: Db, amfi_code: int) -> Scheme:
    found = db.scalars(select(Scheme).where(Scheme.amfi_code == amfi_code)).one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No scheme has the AMFI code {amfi_code}.")
    return found


@router.get("")
def list_exit_loads(db: Db) -> list[ExitLoadOut]:
    """Every scheme with an exit load entered, by name."""
    return [_out(scheme, schedule) for scheme, schedule in exit_loads.schedules(db)]


@router.get("/{amfi_code}", responses=problems(404))
def get_exit_load(amfi_code: int, db: Db) -> ExitLoadOut:
    """One scheme's exit load, or why there is none."""
    scheme = _scheme(db, amfi_code)
    return _out(scheme, exit_loads.schedule_of(db, scheme.id))


@router.put("/{amfi_code}", responses=problems(404, 422))
def set_exit_load(amfi_code: int, body: ScheduleIn, db: Db, now: Now) -> ExitLoadOut:
    """Enter or replace a scheme's exit load from its scheme document: the tiers, the
    document's link and the day it was checked. Audited as `exit_load_set` with before and
    after; the same values again change nothing.
    """
    try:
        scheme, schedule = exit_loads.set_schedule(db, amfi_code, body.schedule(), now=now)
    except NotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except InvalidEntryError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    db.commit()
    return _out(scheme, schedule)


@router.delete("/{amfi_code}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(404))
def clear_exit_load(amfi_code: int, db: Db, now: Now) -> Response:
    """Clear a scheme's exit load, so the sell preview says none is entered. Audited as
    `exit_load_clear`.
    """
    try:
        exit_loads.clear_schedule(db, amfi_code, now=now)
    except NotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
