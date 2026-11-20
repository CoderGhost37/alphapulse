"""Within-sector company scores (funnel L4), computed when read and never stored.

A sector's companies are its Nifty 500 members at the moment, in their current sectors. Each
Tier A metric of the sector's set gets a robust Z across the members with a value, by the same
rules as sector scoring: at least 5 values, center the median, scale 1.4826 x the median
absolute deviation (1.253314 x the mean absolute deviation when that is 0), clipped at ±3. A
lower-is-better metric's Z has its sign flipped. The composite is Σ weight x Z over Σ weight of
the metrics with a Z for that company; it is partial when the company lacks a Z for a weighed
metric that other companies have one for.
"""

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.companies import metrics, sets
from alphapulse.companies.metrics import MetricDirection, Missing
from alphapulse.companies.sets import MetricSet, SetEntry
from alphapulse.models import Instrument, Sector
from alphapulse.models.enums import FactorRunStatus
from alphapulse.scoring import sector_index, zscore
from alphapulse.scoring.zscore import Spread


class UnknownSectorError(LookupError):
    pass


@dataclass(frozen=True)
class Score:
    """One company's value of one Tier A metric, its Z, why either is missing, and how the value
    was adjusted.
    """

    raw: Decimal | None
    z: Decimal | None
    reason: str | None
    note: str | None = None


@dataclass(frozen=True)
class MetricSpread:
    entry: SetEntry
    with_value: int
    # None for a Tier B KPI, which has no values yet.
    spread: Spread | None


@dataclass(frozen=True)
class CompanyScore:
    instrument_id: int
    symbol: str | None
    name: str
    composite: Decimal | None
    partial: bool
    metrics_used: int
    rank: int | None
    # By metric id, Tier A only.
    scores: Mapping[str, Score]


@dataclass(frozen=True)
class SectorCompanies:
    sector_code: str
    sector_name: str
    at: datetime
    metric_set: MetricSet
    metrics: tuple[MetricSpread, ...]
    companies: tuple[CompanyScore, ...]


def _no_z(spread: Spread) -> str:
    if spread.status == FactorRunStatus.TOO_FEW:
        return f"{spread.count} companies have a value, and a Z needs {zscore.MIN_VALUES}"
    return "every company with a value has the same one"


def _score(
    reading: metrics.Reading, direction: MetricDirection, spread: Spread, note: str | None
) -> Score:
    if isinstance(reading, Missing):
        return Score(None, None, reading.reason)
    if spread.center is None or spread.scale is None:
        return Score(reading, None, _no_z(spread), note)
    z = zscore.z_score(reading, spread.center, spread.scale)
    return Score(reading, -z + 0 if direction == MetricDirection.LOWER else z, None, note)


def sector_companies(session: Session, sector_code: str, at: datetime) -> SectorCompanies:
    sector = session.get(Sector, sector_code)
    if sector is None:
        raise UnknownSectorError(f"No sector has the code {sector_code}.")
    ids = [m.instrument_id for m in sector_index.basket(session, at=at).in_sector(sector_code)]
    names = {
        instrument_id: (symbol, name)
        for instrument_id, symbol, name in session.execute(
            select(Instrument.id, Instrument.symbol, Instrument.name).where(Instrument.id.in_(ids))
        )
    }
    return score_sector(sector.code, sector.name, at, metrics.companies(session, ids, at), names)


def score_sector(
    sector_code: str,
    sector_name: str,
    at: datetime,
    companies: Sequence[metrics.Company],
    names: Mapping[int, tuple[str | None, str]],
) -> SectorCompanies:
    """Scores `companies`, every member of the sector at `at`, against each other. `names`
    gives each one's symbol and name by instrument id.
    """
    metric_set = sets.shipped()[sector_code]
    spreads = []
    scores: dict[int, dict[str, Score]] = {company.instrument_id: {} for company in companies}
    for entry in metric_set.entries:
        if entry.metric is None:
            spreads.append(MetricSpread(entry, 0, None))
            continue
        readings = [entry.metric.read(company, entry.min_years) for company in companies]
        values = [reading for reading in readings if not isinstance(reading, Missing)]
        spread = zscore.cross_section(values)
        spreads.append(MetricSpread(entry, len(values), spread))
        metric = entry.metric
        for company, reading in zip(companies, readings, strict=True):
            scores[company.instrument_id][entry.id] = _score(
                reading, metric.direction, spread, metric.note(company)
            )

    weights = {entry.id: entry.weight for entry in metric_set.entries}
    weighed = {
        found.entry.id
        for found in spreads
        if found.entry.weight > 0
        and found.spread is not None
        and found.spread.status == FactorRunStatus.SCORED
    }
    unranked = []
    for company in companies:
        zs = {
            metric_id: score.z
            for metric_id, score in scores[company.instrument_id].items()
            if score.z is not None
        }
        weighted = zscore.weigh(zs, weights)
        symbol, name = names[company.instrument_id]
        unranked.append(
            CompanyScore(
                instrument_id=company.instrument_id,
                symbol=symbol,
                name=name,
                composite=weighted.composite,
                partial=bool(weighed - zs.keys()),
                metrics_used=weighted.factors_used,
                rank=None,
                scores=scores[company.instrument_id],
            )
        )
    ranked = sorted(
        (c for c in unranked if c.composite is not None),
        key=lambda c: (-(c.composite or 0), c.symbol or c.name),
    )
    rest = sorted((c for c in unranked if c.composite is None), key=lambda c: c.symbol or c.name)
    return SectorCompanies(
        sector_code=sector_code,
        sector_name=sector_name,
        at=at,
        metric_set=metric_set,
        metrics=tuple(spreads),
        companies=(
            *(
                dataclasses.replace(company, rank=rank)
                for rank, company in enumerate(ranked, start=1)
            ),
            *rest,
        ),
    )
