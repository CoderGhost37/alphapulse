"""The funnel's seven sector factors, built or not, and how each built one is read.

`FACTORS` is the one list. Building a later factor is giving its entry a reader: the tables,
the API and the screen already carry all seven. A reader gives every sector in `SECTORS` a
reading as of a moment, with the inputs that made it. A research run stores those inputs as
they stood, so a run still explains its numbers after a theme or a series changes.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models.enums import Factor, MacroFrequency, ZKind
from alphapulse.scoring import activity
from alphapulse.scoring.activity import ActivityStatus
from alphapulse.themes import register


class RawUnit(StrEnum):
    """How a factor's raw value reads, which the screen formats it by."""

    STRENGTH = "strength"
    PERCENT = "percent"
    PERCENTAGE_POINTS = "percentage_points"


@dataclass(frozen=True)
class TailwindTerm:
    theme_id: int
    title: str
    counted_strength: Decimal
    exposure: int
    contribution: Decimal


@dataclass(frozen=True)
class TailwindInputs:
    # Largest effect first.
    terms: tuple[TailwindTerm, ...]
    kind: Literal[Factor.MACRO_TAILWIND] = Factor.MACRO_TAILWIND


@dataclass(frozen=True)
class SnapshotSeries:
    id: int
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int


@dataclass(frozen=True)
class GrowthTerm:
    period: date
    value: Decimal
    year_ago: date
    year_ago_value: Decimal
    growth: Decimal


@dataclass(frozen=True)
class ActivityInputs:
    activity_status: ActivityStatus
    series: SnapshotSeries | None
    latest_period: date | None
    recent_periods: int
    recent_growth: Decimal | None
    trailing_growth: Decimal | None
    # Newest first.
    terms: tuple[GrowthTerm, ...]
    kind: Literal[Factor.ACTIVITY_ACCELERATION] = Factor.ACTIVITY_ACCELERATION


Inputs = TailwindInputs | ActivityInputs


@dataclass(frozen=True)
class Reading:
    """One sector's value of one factor. No raw value means missing; a raw value that is not
    scorable is shown but skipped. `detail` says why for either.
    """

    raw: Decimal | None
    scorable: bool
    detail: str | None
    inputs: Inputs


Reader = Callable[[Session, datetime], Mapping[str, Reading]]


@dataclass(frozen=True)
class FactorDef:
    factor: Factor
    name: str
    raw_unit: RawUnit
    z_kind: ZKind
    read: Reader | None


def _tailwind(session: Session, as_of: datetime) -> dict[str, Reading]:
    found = register.tailwind(session, today=as_of.astimezone(IST).date())
    return {
        sector.sector_code: Reading(
            sector.tailwind,
            True,
            None,
            TailwindInputs(
                tuple(
                    TailwindTerm(
                        term.theme_id,
                        term.title,
                        term.counted_strength,
                        term.exposure,
                        term.contribution,
                    )
                    for term in sector.contributions
                )
            ),
        )
        for sector in found
    }


def _activity(session: Session, as_of: datetime) -> dict[str, Reading]:
    readings = {}
    for sector in activity.activity(session, as_of=as_of):
        measured = sector.measure
        series = None if sector.choice is None else sector.choice.series
        inputs = ActivityInputs(
            activity_status=measured.status,
            series=None
            if series is None
            else SnapshotSeries(
                series.id,
                series.code,
                series.name,
                series.unit,
                series.frequency,
                series.year_start_month,
            ),
            latest_period=measured.latest_period,
            recent_periods=measured.recent_periods,
            recent_growth=measured.recent_growth,
            trailing_growth=measured.trailing_growth,
            terms=tuple(
                GrowthTerm(
                    term.period,
                    term.value,
                    term.year_ago,
                    term.year_ago_value,
                    activity.rounded(term.growth),
                )
                for term in measured.terms
            ),
        )
        readings[sector.sector_code] = Reading(
            measured.acceleration,
            measured.status == ActivityStatus.MEASURED,
            measured.detail,
            inputs,
        )
    return readings


FACTORS: tuple[FactorDef, ...] = (
    FactorDef(
        Factor.MACRO_TAILWIND,
        "Macro tailwind",
        RawUnit.STRENGTH,
        ZKind.ACROSS_SECTORS,
        _tailwind,
    ),
    FactorDef(
        Factor.ACTIVITY_ACCELERATION,
        "Activity acceleration",
        RawUnit.PERCENTAGE_POINTS,
        ZKind.ACROSS_SECTORS,
        _activity,
    ),
    FactorDef(
        Factor.EARNINGS_MOMENTUM,
        "Earnings momentum",
        RawUnit.PERCENT,
        ZKind.ACROSS_SECTORS,
        None,
    ),
    FactorDef(
        Factor.RELATIVE_STRENGTH,
        "Relative strength",
        RawUnit.PERCENTAGE_POINTS,
        ZKind.ACROSS_SECTORS,
        None,
    ),
    FactorDef(Factor.VALUATION, "Valuation", RawUnit.PERCENT, ZKind.OWN_HISTORY, None),
    FactorDef(Factor.BREADTH, "Breadth", RawUnit.PERCENT, ZKind.ACROSS_SECTORS, None),
    FactorDef(Factor.FOREIGN_FLOWS, "Foreign flows", RawUnit.PERCENT, ZKind.ACROSS_SECTORS, None),
)
BY_FACTOR: Mapping[Factor, FactorDef] = {definition.factor: definition for definition in FACTORS}


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:f}"


def _decimal(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def inputs_json(inputs: Inputs) -> dict[str, Any]:
    match inputs:
        case TailwindInputs():
            return {
                "kind": inputs.kind.value,
                "terms": [
                    {
                        "theme_id": term.theme_id,
                        "title": term.title,
                        "counted_strength": _text(term.counted_strength),
                        "exposure": term.exposure,
                        "contribution": _text(term.contribution),
                    }
                    for term in inputs.terms
                ],
            }
        case ActivityInputs():
            series = inputs.series
            return {
                "kind": inputs.kind.value,
                "activity_status": inputs.activity_status.value,
                "series": None
                if series is None
                else {
                    "id": series.id,
                    "code": series.code,
                    "name": series.name,
                    "unit": series.unit,
                    "frequency": series.frequency.value,
                    "year_start_month": series.year_start_month,
                },
                "latest_period": None
                if inputs.latest_period is None
                else inputs.latest_period.isoformat(),
                "recent_periods": inputs.recent_periods,
                "recent_growth": _text(inputs.recent_growth),
                "trailing_growth": _text(inputs.trailing_growth),
                "terms": [
                    {
                        "period": term.period.isoformat(),
                        "value": _text(term.value),
                        "year_ago": term.year_ago.isoformat(),
                        "year_ago_value": _text(term.year_ago_value),
                        "growth": _text(term.growth),
                    }
                    for term in inputs.terms
                ],
            }


def parse_inputs(stored: Mapping[str, Any]) -> Inputs:
    match Factor(stored["kind"]):
        case Factor.MACRO_TAILWIND:
            return TailwindInputs(
                tuple(
                    TailwindTerm(
                        term["theme_id"],
                        term["title"],
                        Decimal(term["counted_strength"]),
                        term["exposure"],
                        Decimal(term["contribution"]),
                    )
                    for term in stored["terms"]
                )
            )
        case Factor.ACTIVITY_ACCELERATION:
            series = stored["series"]
            return ActivityInputs(
                activity_status=ActivityStatus(stored["activity_status"]),
                series=None
                if series is None
                else SnapshotSeries(
                    series["id"],
                    series["code"],
                    series["name"],
                    series["unit"],
                    MacroFrequency(series["frequency"]),
                    series["year_start_month"],
                ),
                latest_period=_day(stored["latest_period"]),
                recent_periods=stored["recent_periods"],
                recent_growth=_decimal(stored["recent_growth"]),
                trailing_growth=_decimal(stored["trailing_growth"]),
                terms=tuple(
                    GrowthTerm(
                        date.fromisoformat(term["period"]),
                        Decimal(term["value"]),
                        date.fromisoformat(term["year_ago"]),
                        Decimal(term["year_ago_value"]),
                        Decimal(term["growth"]),
                    )
                    for term in stored["terms"]
                ),
            )
        case unbuilt:
            raise ValueError(f"no stored inputs shape for {unbuilt}")
