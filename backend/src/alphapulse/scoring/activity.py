"""Funnel factor 2, activity acceleration: how a sector's real activity is growing lately
compared with the past year, from one official series Kushagra chose for it.

Growth is the change on the same period a year earlier, in percent, worked out here from the
series' levels so monthly and quarterly series follow one rule. Acceleration is the average
growth over the latest 3 months minus the average over the latest 12, in percentage points. A
quarterly series has one quarter in 3 months and four in 12. A sector with no series, or a
series without every value the windows need, has no value and skips the factor.

Values are those known at the moment asked, so a score for a past day uses only what had been
published by then. This module is the only writer of `sector_activity_series`, and every
change is in `audit_log`.
"""

import decimal
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.macro import catalogue
from alphapulse.models import AuditLog, MacroObservation, MacroSeries, Sector, SectorActivitySeries
from alphapulse.models.enums import MacroFrequency, Source
from alphapulse.universe.importer import sync_sectors
from alphapulse.universe.sectors import SECTORS

RECENT_MONTHS = 3
TRAILING_MONTHS = 12
YEAR_AGO_MONTHS = 12
MONTHS_PER_PERIOD: Mapping[MacroFrequency, int] = {
    MacroFrequency.MONTHLY: 1,
    MacroFrequency.QUARTERLY: 3,
}
# Results are rounded here once, after the arithmetic, so nothing downstream rounds twice.
PLACES = Decimal("0.0001")
# Enough digits to round any ratio of two `macro_observation` values (Numeric(32, 16)).
_PRECISION = 60
# How old the newest period may be, from its first day to the start of the month asked about,
# before the series counts as stopped. MOSPI publishes IIP about six weeks after a month ends
# and GVA about two months after a quarter ends; these allow one late release on top.
STALE_AFTER_MONTHS: Mapping[MacroFrequency, int] = {
    MacroFrequency.MONTHLY: 4,
    MacroFrequency.QUARTERLY: 9,
}

_SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class ActivityError(Exception):
    """A refused change to a sector's activity series."""


class NotFoundError(ActivityError):
    pass


class InvalidChangeError(ActivityError):
    pass


class ActivityStatus(StrEnum):
    MEASURED = "measured"
    NO_SERIES = "no_series"
    NOT_ENOUGH_DATA = "not_enough_data"
    STALE = "stale"


class ChoiceOutcome(StrEnum):
    SET = "set"
    UNCHANGED = "unchanged"


def is_activity_series(series: MacroSeries) -> bool:
    """A level of India's real output: an IIP index or real GVA by quarter.

    Prices, inflation and growth rates are left out: the factor works out growth itself, and a
    price is not activity.
    """
    if series.source != Source.MOSPI or series.geography != "IND":
        return False
    if series.frequency == MacroFrequency.MONTHLY:
        return series.code.startswith("iip:") and series.code.endswith(":index")
    if series.frequency == MacroFrequency.QUARTERLY:
        return series.code.startswith("nas:") and series.code.endswith(":constant")
    return False


def _iip(kind: str, category: str, sub_category: str = "") -> str:
    return catalogue.iip_series(catalogue.IIP_BASE_YEAR, kind, category, sub_category, "index").code


def _iip_manufacturing(sub_category: str) -> str:
    return _iip("Sectoral", "Manufacturing", sub_category)


@dataclass(frozen=True)
class Suggestion:
    series_code: str
    reason: str


# Starting points from the funnel plan's table, which Kushagra confirms one by one; nothing is
# set until he does. Labels are MOSPI's own, as its IIP API sent them on 19 Nov 2026. Banks,
# NBFCs, realty, IT and pharma exports wait for RBI and trade series AlphaPulse does not store.
SUGGESTIONS: Mapping[str, Suggestion] = {
    "capital_goods": Suggestion(
        _iip("Use-based category", "Capital Goods"),
        "IIP capital goods measures the output of machinery and equipment that capital goods "
        "makers sell.",
    ),
    "autos": Suggestion(
        _iip_manufacturing("Manufacture of Motor Vehicles, Trailers and Semi-trailers"),
        "IIP motor vehicles measures vehicle and trailer output.",
    ),
    "fmcg": Suggestion(
        _iip("Use-based category", "Consumer Non-durables"),
        "IIP consumer non-durables measures the output of everyday goods such as food, soap "
        "and medicines.",
    ),
    "consumer_durables": Suggestion(
        _iip("Use-based category", "Consumer Durables"),
        "IIP consumer durables measures the output of appliances, electronics and other "
        "long-lived goods.",
    ),
    "healthcare": Suggestion(
        _iip_manufacturing(
            "Manufacture of basic pharmaceutical products and pharmaceutical preparations"
        ),
        "IIP pharmaceuticals measures drug output, the largest listed part of healthcare. "
        "Hospitals are not in it.",
    ),
    "construction_materials": Suggestion(
        _iip_manufacturing("Manufacture of Other Non-metallic Mineral Products"),
        "IIP non-metallic mineral products is mostly cement, with glass and ceramics.",
    ),
    "construction": Suggestion(
        catalogue.gva_series(5).code,
        "Real GVA of construction measures the activity of the industry itself, by quarter.",
    ),
    "metals_mining": Suggestion(
        _iip_manufacturing("Manufacture of Basic Metals"),
        "IIP basic metals measures steel, aluminium and other metal output. Mining is not in it.",
    ),
    "oil_gas": Suggestion(
        _iip_manufacturing("Manufacture of Coke and Refined Petroleum Products"),
        "IIP coke and refined petroleum measures refinery output.",
    ),
    "power": Suggestion(
        _iip("Sectoral", "Electricity & Gas Supply", "Electricity"),
        "IIP electricity measures power generation.",
    ),
    "chemicals": Suggestion(
        _iip_manufacturing("Manufacture of Chemicals and Chemical Products"),
        "IIP chemicals measures chemical output.",
    ),
    "textiles": Suggestion(
        _iip_manufacturing("Manufacture of Textiles"),
        "IIP textiles measures yarn and fabric output. Apparel is a separate series.",
    ),
    "forest_materials": Suggestion(
        _iip_manufacturing("Manufacture of Paper and Paper Products"),
        "IIP paper measures paper and paperboard output.",
    ),
}


@dataclass(frozen=True)
class SeriesRef:
    id: int
    code: str
    name: str
    unit: str
    frequency: MacroFrequency
    year_start_month: int

    @classmethod
    def of(cls, series: MacroSeries) -> "SeriesRef":
        return cls(
            series.id,
            series.code,
            series.name,
            series.unit,
            series.frequency,
            series.year_start_month,
        )


@dataclass(frozen=True)
class Choice:
    series: SeriesRef
    reason: str
    updated_at: datetime


@dataclass(frozen=True)
class GrowthTerm:
    period: date
    value: Decimal
    year_ago: date
    year_ago_value: Decimal
    # Percent on the same period a year earlier, unrounded.
    growth: Decimal


@dataclass(frozen=True)
class Measure:
    """What a series' values known at a moment give, or why they give nothing."""

    status: ActivityStatus
    detail: str | None
    latest_period: date | None
    # Newest first. The first `recent_periods` are the 3-month window.
    terms: tuple[GrowthTerm, ...]
    recent_periods: int
    recent_growth: Decimal | None
    trailing_growth: Decimal | None
    acceleration: Decimal | None


@dataclass(frozen=True)
class SectorActivity:
    sector_code: str
    sector_name: str
    choice: Choice | None
    suggestion: Suggestion | None
    # The suggested series as stored, or None until its job has stored it.
    suggested_series: SeriesRef | None
    measure: Measure


def _shift(period: date, months: int) -> date:
    index = period.year * 12 + period.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, Decimal(0)) / len(values)


def rounded(value: Decimal) -> Decimal:
    with decimal.localcontext(prec=_PRECISION):
        return value.quantize(PLACES, rounding=decimal.ROUND_HALF_EVEN) + 0


def _no_value(status: ActivityStatus, detail: str, latest: date | None = None) -> Measure:
    return Measure(status, detail, latest, (), 0, None, None, None)


def measure(frequency: MacroFrequency, values: Mapping[date, Decimal]) -> Measure:
    """Growth, the two averages and acceleration from one series' levels by period start."""
    step = MONTHS_PER_PERIOD[frequency]
    if not values:
        return _no_value(ActivityStatus.NOT_ENOUGH_DATA, "The series has no values yet.")
    latest = max(values)
    periods = [_shift(latest, -step * n) for n in range(TRAILING_MONTHS // step)]
    terms = []
    with decimal.localcontext(prec=_PRECISION):
        for period in periods:
            year_ago = _shift(period, -YEAR_AGO_MONTHS)
            for needed in (period, year_ago):
                if needed not in values:
                    return _no_value(
                        ActivityStatus.NOT_ENOUGH_DATA,
                        f"No value for the period starting {needed.isoformat()}, which the "
                        "12-month average needs.",
                        latest,
                    )
            if values[year_ago] <= 0:
                return _no_value(
                    ActivityStatus.NOT_ENOUGH_DATA,
                    f"The value for the period starting {year_ago.isoformat()} is not above "
                    "zero, so growth on it is undefined.",
                    latest,
                )
            growth = (values[period] / values[year_ago] - 1) * 100
            terms.append(GrowthTerm(period, values[period], year_ago, values[year_ago], growth))
        recent_periods = RECENT_MONTHS // step
        recent = _mean([term.growth for term in terms[:recent_periods]])
        trailing = _mean([term.growth for term in terms])
        acceleration = recent - trailing
    return Measure(
        ActivityStatus.MEASURED,
        None,
        latest,
        tuple(terms),
        recent_periods,
        rounded(recent),
        rounded(trailing),
        rounded(acceleration),
    )


def _unless_stale(frequency: MacroFrequency, measured: Measure, today: date) -> Measure:
    """A measured series whose newest period is too old keeps its values for display but is
    marked stale, so scoring skips it: MOSPI may have stopped it, as at a rebase.
    """
    oldest_current = _shift(today.replace(day=1), -STALE_AFTER_MONTHS[frequency])
    if (
        measured.status != ActivityStatus.MEASURED
        or measured.latest_period is None
        or measured.latest_period >= oldest_current
    ):
        return measured
    return replace(
        measured,
        status=ActivityStatus.STALE,
        detail=f"The newest value is for the period starting {measured.latest_period.isoformat()}"
        f", older than {oldest_current.isoformat()}, so the series may have stopped.",
    )


def known_values(session: Session, series_id: int, as_of: datetime) -> dict[date, Decimal]:
    """Each period's value as known at `as_of`: its latest revision stored by then."""
    rows = session.execute(
        select(MacroObservation.period_start, MacroObservation.value)
        .where(MacroObservation.series_id == series_id, MacroObservation.known_from <= as_of)
        .order_by(MacroObservation.period_start, MacroObservation.known_from)
    )
    return {period: value for period, value in rows}


def activity(session: Session, *, as_of: datetime) -> list[SectorActivity]:
    """Every sector in the funnel's order, with its chosen series and what it measures."""
    chosen = {
        row.sector_code: (row, series)
        for row, series in session.execute(
            select(SectorActivitySeries, MacroSeries).join(
                MacroSeries, MacroSeries.id == SectorActivitySeries.series_id
            )
        ).all()
    }
    suggested = {
        series.code: series
        for series in session.scalars(
            select(MacroSeries).where(
                MacroSeries.source == Source.MOSPI,
                MacroSeries.code.in_([s.series_code for s in SUGGESTIONS.values()]),
            )
        )
    }
    result = []
    for sector in SECTORS:
        suggestion = SUGGESTIONS.get(sector.code)
        stored_suggestion = suggested.get(suggestion.series_code) if suggestion else None
        found = chosen.get(sector.code)
        if found is None:
            choice = None
            measured = _no_value(ActivityStatus.NO_SERIES, "No series is chosen for this sector.")
        else:
            row, series = found
            choice = Choice(SeriesRef.of(series), row.reason, row.updated_at)
            measured = _unless_stale(
                series.frequency,
                measure(series.frequency, known_values(session, series.id, as_of)),
                as_of.astimezone(IST).date(),
            )
        result.append(
            SectorActivity(
                sector.code,
                sector.name,
                choice,
                suggestion,
                None if stored_suggestion is None else SeriesRef.of(stored_suggestion),
                measured,
            )
        )
    return result


def activity_series(session: Session) -> list[SeriesRef]:
    """Every stored series a sector can measure its activity with, by name."""
    candidates = session.scalars(
        select(MacroSeries)
        .where(MacroSeries.source == Source.MOSPI, MacroSeries.geography == "IND")
        .order_by(MacroSeries.name, MacroSeries.id)
    )
    return [SeriesRef.of(series) for series in candidates if is_activity_series(series)]


def _choice_json(row: SectorActivitySeries) -> dict[str, Any]:
    return {"series_id": row.series_id, "reason": row.reason}


def _audit(
    session: Session,
    now: datetime,
    action: str,
    sector_code: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action=action,
            entity_type="sector",
            entity_id=sector_code,
            before=before,
            after=after,
        )
    )


def set_series(
    session: Session, sector_code: str, series_id: int, reason: str, *, now: datetime
) -> ChoiceOutcome:
    """Choose the series that measures a sector's activity, in the caller's transaction."""
    if sector_code not in _SECTOR_NAMES:
        raise NotFoundError(f"no sector {sector_code!r}")
    series = session.get(MacroSeries, series_id)
    if series is None:
        raise NotFoundError(f"no macro series {series_id}")
    if not is_activity_series(series):
        raise InvalidChangeError(
            f"{series.name} is not an activity series. Choose an IIP index or real GVA by quarter."
        )
    if session.get(Sector, sector_code) is None:
        sync_sectors(session)
    # Two first choices for one sector would both insert; the sector's row lock orders them.
    session.execute(
        select(Sector.code).where(Sector.code == sector_code).with_for_update(key_share=True)
    )
    row = session.get(SectorActivitySeries, sector_code, with_for_update=True)
    if row is not None and (row.series_id, row.reason) == (series_id, reason):
        return ChoiceOutcome.UNCHANGED
    before = None if row is None else _choice_json(row)
    if row is None:
        row = SectorActivitySeries(sector_code=sector_code)
        session.add(row)
    row.series_id = series_id
    row.reason = reason
    row.updated_at = now
    session.flush()
    _audit(session, now, "set_sector_activity_series", sector_code, before, _choice_json(row))
    return ChoiceOutcome.SET


def remove_series(session: Session, sector_code: str, *, now: datetime) -> None:
    """The sector no longer measures its activity with any series."""
    row = session.get(SectorActivitySeries, sector_code, with_for_update=True)
    if row is None:
        raise NotFoundError(f"sector {sector_code!r} has no activity series")
    before = _choice_json(row)
    session.delete(row)
    _audit(session, now, "remove_sector_activity_series", sector_code, before, None)
