"""Research runs: dated snapshots of every built sector factor, with robust Z-scores across
sectors and a weighted composite. The only writer of `research_run`, `research_run_factor`,
`sector_factor_value` and `sector_score`, and of the factor weights in `user_settings`.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import ColumnElement, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import (
    AuditLog,
    ResearchRun,
    ResearchRunFactor,
    Sector,
    SectorFactorValue,
    SectorScore,
    UserSettings,
)
from alphapulse.models.enums import (
    Factor,
    FactorRunStatus,
    ScaleRule,
    SectorStage,
    ValueStatus,
    ZKind,
)
from alphapulse.scoring import stage, zscore
from alphapulse.scoring.factors import (
    BY_FACTOR,
    FACTORS,
    FactorDef,
    Inputs,
    RawUnit,
    Reading,
    inputs_json,
    parse_inputs,
)
from alphapulse.scoring.sector_index import Moment, months_before
from alphapulse.universe.importer import sync_sectors
from alphapulse.universe.sectors import SECTORS

# The scoring rules in `zscore` and here. A change to them after it ships needs a new string,
# so a run always names the rules its numbers came from.
METHOD = "sector-z/1"
WEIGHTS_KEY = "factor_weights"
DEFAULT_WEIGHT = Decimal("1.00")
# Valuation's interim reader (`ey-own-history/1`) has only about 3.5 years of history, over
# which most sectors read cheap, and a sector without a value skips it; weighing it by default
# would lift every sector that has one. It is scored and shown, and weighed once Kushagra says.
DEFAULT_WEIGHTS: Mapping[Factor, Decimal] = {Factor.VALUATION: Decimal("0.00")}
MAX_WEIGHT = Decimal(10)
_WEIGHT_PLACES = Decimal("0.01")
_WEIGHT_TEXT = re.compile(r"\d{1,2}(\.\d{1,2})?")
_RUN_LOCK = int.from_bytes(
    hashlib.blake2b(b"alphapulse.research_run", digest_size=8).digest(), "big", signed=True
)


class InvalidWeightsError(ValueError):
    pass


@dataclass(frozen=True)
class FactorWeights:
    """A weight for every factor, from 0 to 10 with at most 2 places. At least one built factor
    weighs more than 0. A factor weighted 0 is left out of every composite.
    """

    by_factor: Mapping[Factor, Decimal]

    @classmethod
    def parse(cls, raw: Mapping[str, str]) -> "FactorWeights":
        known = {factor.value for factor in Factor}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise InvalidWeightsError(f"Unknown factors: {', '.join(unknown)}.")
        missing = [factor for factor in Factor if factor.value not in raw]
        if missing:
            names = ", ".join(BY_FACTOR[factor].name for factor in missing)
            raise InvalidWeightsError(f"Give a weight for every factor. Missing: {names}.")
        weights = {}
        for factor in Factor:
            text = raw[factor.value].strip()
            name = BY_FACTOR[factor].name
            if not _WEIGHT_TEXT.fullmatch(text) or Decimal(text) > MAX_WEIGHT:
                raise InvalidWeightsError(
                    f"{name}: {text!r} is not a weight. Use a number from 0 to 10 with at most "
                    "2 decimal places."
                )
            weights[factor] = Decimal(text).quantize(_WEIGHT_PLACES)
        if not any(weights[d.factor] > 0 for d in BY_FACTOR.values() if d.read is not None):
            raise InvalidWeightsError(
                "Give at least one built factor a weight above 0, or no sector has a composite."
            )
        return cls(weights)

    def as_json(self) -> dict[str, str]:
        return {factor.value: f"{weight:f}" for factor, weight in self.by_factor.items()}


def factor_weights(session: Session) -> FactorWeights:
    """The weights Kushagra set. A factor with none stored, such as one added since, takes its
    default: 1, or 0 for valuation.
    """
    found = session.get(UserSettings, WEIGHTS_KEY)
    stored = {} if found is None else found.value
    return FactorWeights(
        {
            factor: Decimal(stored.get(factor.value, DEFAULT_WEIGHTS.get(factor, DEFAULT_WEIGHT)))
            for factor in Factor
        }
    )


def set_factor_weights(session: Session, weights: FactorWeights, *, now: datetime) -> None:
    """Replace the weights in the caller's transaction. The same weights again change nothing.
    A run already taken keeps the weights it was taken with.
    """
    before = factor_weights(session)
    if before == weights:
        return
    value = weights.as_json()
    statement = insert(UserSettings).values(key=WEIGHTS_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_factor_weights",
            entity_type="user_settings",
            entity_id=WEIGHTS_KEY,
            before=before.as_json(),
            after=value,
        )
    )


class RunNotFoundError(LookupError):
    pass


class TakeOutcome(StrEnum):
    TAKEN = "taken"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class TakeResult:
    outcome: TakeOutcome
    run_id: int
    rows_written: int


def _reading_state(reading: Reading) -> list[str | None]:
    """A reading's state and raw value, and the center and scale of its own history, which
    move its Z when the raw value does not.
    """
    state = "missing" if reading.raw is None else "usable" if reading.scorable else "skipped"
    found = [state, None if reading.raw is None else f"{zscore.stat(reading.raw):f}"]
    history = reading.history
    if history is not None:
        found += [_text(history.center), _text(history.scale)]
    return found


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:f}"


def _stage_state(reading: stage.StageReading) -> list[str | int]:
    """The week and the reason are left out, so a later week that reads the same is no new
    run, as a month with no new data is none.
    """
    rs = reading.rs
    if isinstance(rs, str):
        return []
    return [f"{rs.trend:f}", f"{rs.trend_before:f}", rs.weeks_above]


def _fingerprint(
    weights: FactorWeights,
    readings: Mapping[Factor, Mapping[str, Reading]],
    stages: Mapping[str, stage.StageReading],
) -> str:
    """Inputs are left out, so renaming a theme is no new run. A reader's method label is in,
    so a new reader is a new run even when every value it gives is missing.
    """
    payload = {
        "stages": {code: _stage_state(reading) for code, reading in stages.items()},
        "method": METHOD,
        "reader_methods": sorted(
            {
                method
                for by_sector in readings.values()
                for reading in by_sector.values()
                if (method := inputs_json(reading.inputs).get("method")) is not None
            }
        ),
        "weights": weights.as_json(),
        "readings": {
            factor.value: {code: _reading_state(reading) for code, reading in by_sector.items()}
            for factor, by_sector in readings.items()
        },
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class _Scoring:
    """What a built factor gave in a run, and the spread each sector's Z is measured from."""

    status: FactorRunStatus
    scale_rule: ScaleRule | None
    values_count: int
    z_kind: ZKind
    spreads: Mapping[str, zscore.Spread]


def _scoring(definition: FactorDef, readings: Mapping[str, Reading]) -> _Scoring:
    usable = {
        code: reading.raw
        for code, reading in readings.items()
        if reading.scorable and reading.raw is not None
    }
    match definition.z_kind:
        case ZKind.ACROSS_SECTORS:
            section = zscore.cross_section([zscore.stat(raw) for raw in usable.values()])
            return _Scoring(
                section.status,
                section.scale_rule,
                section.count,
                definition.z_kind,
                dict.fromkeys(readings, section),
            )
        case ZKind.OWN_HISTORY:
            spreads = {}
            for code, reading in readings.items():
                if reading.history is None:
                    raise ValueError(f"{definition.name} gave {code} no history to score against")
                spreads[code] = reading.history
            statuses = {spreads[code].status for code in usable}
            status = next(
                (
                    found
                    for found in (FactorRunStatus.SCORED, FactorRunStatus.NO_SPREAD)
                    if found in statuses
                ),
                FactorRunStatus.TOO_FEW,
            )
            rule = ScaleRule.PER_SECTOR if status == FactorRunStatus.SCORED else None
            return _Scoring(status, rule, len(usable), definition.z_kind, spreads)


@dataclass(frozen=True)
class Scored:
    """Each built factor's scoring and each sector's Zs and weighted composite."""

    scorings: Mapping[Factor, _Scoring]
    zs: Mapping[str, Mapping[Factor, Decimal]]
    weighted: Mapping[str, zscore.Weighted[Factor]]


def score(readings: Mapping[Factor, Mapping[str, Reading]], weights: FactorWeights) -> Scored:
    """Robust Zs for every factor read, by its kind, and each sector's composite under
    `weights`. A factor with no Z for a sector is left out of its composite.
    """
    scorings = {factor: _scoring(BY_FACTOR[factor], found) for factor, found in readings.items()}
    codes = {code for found in readings.values() for code in found}
    zs: dict[str, dict[Factor, Decimal]] = {}
    for code in codes:
        zs[code] = {}
        for factor, scoring in scorings.items():
            reading = readings[factor][code]
            spread = scoring.spreads[code]
            if (
                spread.center is not None
                and spread.scale is not None
                and reading.scorable
                and reading.raw is not None
            ):
                zs[code][factor] = zscore.z_score(
                    zscore.stat(reading.raw), spread.center, spread.scale
                )
    weighted = {code: zscore.weigh(zs[code], weights.by_factor) for code in codes}
    return Scored(scorings, zs, weighted)


def _no_z(spread: zscore.Spread, z_kind: ZKind) -> str:
    match z_kind, spread.status:
        case ZKind.ACROSS_SECTORS, FactorRunStatus.TOO_FEW:
            return (
                f"Only {spread.count} sectors had a value to score, and a Z across sectors needs "
                f"{zscore.MIN_VALUES}."
            )
        case ZKind.ACROSS_SECTORS, _:
            return "Every sector with a value had the same one, so none stands out."
        case ZKind.OWN_HISTORY, FactorRunStatus.TOO_FEW:
            return (
                f"Only {spread.count} months of the sector's own history, and a Z against it "
                f"needs {zscore.MIN_HISTORY}."
            )
        case _:
            return "Every month of the sector's own history had the same value, so it has no scale."


def _value_row(
    run_id: int,
    code: str,
    factor: Factor,
    reading: Reading,
    spread: zscore.Spread,
    z_kind: ZKind,
    z: Decimal | None,
    contribution: Decimal | None,
) -> SectorFactorValue:
    row = SectorFactorValue(
        run_id=run_id,
        sector_code=code,
        factor=factor,
        raw=None if reading.raw is None else zscore.stat(reading.raw),
        inputs=inputs_json(reading.inputs),
    )
    if reading.raw is None:
        row.status, row.detail = ValueStatus.MISSING, reading.detail
    elif not reading.scorable:
        row.status, row.detail = ValueStatus.SKIPPED, reading.detail
    elif z is None:
        row.status, row.detail = ValueStatus.UNSCORED, _no_z(spread, z_kind)
    else:
        row.status = ValueStatus.SCORED
        row.center, row.scale, row.z, row.contribution = (
            spread.center,
            spread.scale,
            z,
            contribution,
        )
    return row


def take_run(session: Session, *, now: datetime, job_run_id: int | None = None) -> TakeResult:
    """Snapshot every built factor for every funnel sector as of `now`, in the caller's
    transaction. When nothing a run depends on changed since the latest run, that run is the
    answer and nothing is written.
    """
    session.execute(select(func.pg_advisory_xact_lock(_RUN_LOCK)))
    sync_sectors(session)
    weights = factor_weights(session)
    codes = [sector.code for sector in SECTORS]
    readings = {}
    for definition in FACTORS:
        if definition.read is not None:
            found = definition.read(session, Moment.at(now))
            readings[definition.factor] = {code: found[code] for code in codes}
    stages = stage.read(session, now)
    fingerprint = _fingerprint(weights, readings, {code: stages[code] for code in codes})
    latest = session.scalars(
        select(ResearchRun).order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc()).limit(1)
    ).first()
    if latest is not None and latest.fingerprint == fingerprint:
        return TakeResult(TakeOutcome.UNCHANGED, latest.id, 0)

    run = ResearchRun(taken_at=now, job_run_id=job_run_id, method=METHOD, fingerprint=fingerprint)
    session.add(run)
    session.flush()
    scored = score(readings, weights)
    for definition in FACTORS:
        factor = definition.factor
        scoring = scored.scorings.get(factor)
        session.add(
            ResearchRunFactor(
                run_id=run.id,
                factor=factor,
                weight=weights.by_factor[factor],
                status=FactorRunStatus.NOT_BUILT if scoring is None else scoring.status,
                z_kind=definition.z_kind,
                scale_rule=None if scoring is None else scoring.scale_rule,
                values_count=0 if scoring is None else scoring.values_count,
            )
        )
    session.flush()
    rows = 1 + len(FACTORS)
    for code in codes:
        zs = scored.zs[code]
        weighted = scored.weighted[code]
        for factor, scoring in scored.scorings.items():
            session.add(
                _value_row(
                    run.id,
                    code,
                    factor,
                    readings[factor][code],
                    scoring.spreads[code],
                    scoring.z_kind,
                    zs.get(factor),
                    weighted.contributions.get(factor),
                )
            )
        staged = stages[code]
        rs = staged.rs if isinstance(staged.rs, stage.Rs) else None
        session.add(
            SectorScore(
                run_id=run.id,
                sector_code=code,
                composite=weighted.composite,
                weight_used=weighted.weight_used,
                factors_used=weighted.factors_used,
                stage=staged.stage,
                stage_detail=staged.detail,
                stage_week=staged.week,
                rs_trend=None if rs is None else rs.trend,
                rs_trend_before=None if rs is None else rs.trend_before,
                rs_momentum=None if rs is None else rs.momentum,
                weeks_above=None if rs is None else rs.weeks_above,
                early=stage.is_early(staged.stage, zs),
            )
        )
        rows += len(scored.scorings) + 1
    session.flush()
    return TakeResult(TakeOutcome.TAKEN, run.id, rows)


@dataclass(frozen=True)
class RunSummary:
    id: int
    taken_at: datetime
    by_schedule: bool
    method: str
    factors_total: int
    factors_built: int
    factors_scored: int
    factors_weighted: int
    sectors_partial: int


def _summaries(session: Session, *where: ColumnElement[bool]) -> list[RunSummary]:
    scored = ResearchRunFactor.status == FactorRunStatus.SCORED
    factors = (
        select(
            ResearchRunFactor.run_id,
            func.count().label("total"),
            func.count()
            .filter(ResearchRunFactor.status != FactorRunStatus.NOT_BUILT)
            .label("built"),
            func.count().filter(scored).label("scored"),
            func.count().filter(scored, ResearchRunFactor.weight > 0).label("weighted"),
        )
        .group_by(ResearchRunFactor.run_id)
        .subquery()
    )
    partial = (
        select(func.count())
        .select_from(SectorScore)
        .where(SectorScore.run_id == ResearchRun.id, SectorScore.factors_used < factors.c.weighted)
        .correlate(ResearchRun, factors)
        .scalar_subquery()
    )
    rows = session.execute(
        select(
            ResearchRun,
            factors.c.total,
            factors.c.built,
            factors.c.scored,
            factors.c.weighted,
            partial,
        )
        .join(factors, factors.c.run_id == ResearchRun.id)
        .where(*where)
        .order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc())
    ).all()
    return [
        RunSummary(
            run.id,
            run.taken_at,
            run.job_run_id is not None,
            run.method,
            total,
            built,
            scored,
            weighted,
            partial_count,
        )
        for run, total, built, scored, weighted, partial_count in rows
    ]


def runs(session: Session) -> list[RunSummary]:
    """Every run, newest first."""
    return _summaries(session)


def previous_run_id(session: Session, run_id: int) -> int | None:
    run = session.get(ResearchRun, run_id)
    if run is None:
        raise RunNotFoundError(f"no research run {run_id}")
    return session.scalar(
        select(ResearchRun.id)
        .where(tuple_(ResearchRun.taken_at, ResearchRun.id) < tuple_(run.taken_at, run.id))
        .order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc())
        .limit(1)
    )


@dataclass(frozen=True)
class ValueView:
    factor: Factor
    status: ValueStatus
    detail: str | None
    inputs: Inputs
    raw: Decimal | None
    center: Decimal | None
    scale: Decimal | None
    z: Decimal | None
    clipped_from: Decimal | None
    contribution: Decimal | None
    previous_raw: Decimal | None
    previous_z: Decimal | None
    z_change: Decimal | None


@dataclass(frozen=True)
class RunRef:
    id: int
    taken_at: datetime


@dataclass(frozen=True)
class TrendBase:
    """The run a trend is measured from: the newest taken by the IST end of the day `months`
    before the run, clamped to a shorter month's end. An unchanged reading writes no run, so
    that run stands for the day.
    """

    months: int
    run: RunRef | None
    # Why no sector has a trend against it, or None when the two runs are like for like.
    detail: str | None


@dataclass(frozen=True)
class Trend:
    value: Decimal | None
    detail: str | None


@dataclass(frozen=True)
class StageView:
    """A sector's stage as its run stored it. Runs taken before stages were built have no week."""

    value: SectorStage | None
    detail: str | None
    week: date | None
    rs_trend: Decimal | None
    rs_trend_before: Decimal | None
    rs_momentum: Decimal | None
    weeks_above: int | None


@dataclass(frozen=True)
class SectorView:
    sector_code: str
    sector_name: str
    composite: Decimal | None
    weight_used: Decimal
    factors_used: int
    partial: bool
    previous_composite: Decimal | None
    composite_change: Decimal | None
    trend_1m: Trend
    trend_3m: Trend
    stage: StageView
    early: bool
    values: tuple[ValueView, ...]


@dataclass(frozen=True)
class FactorView:
    factor: Factor
    name: str
    raw_unit: RawUnit
    weight: Decimal
    previous_weight: Decimal | None
    status: FactorRunStatus
    z_kind: ZKind
    scale_rule: ScaleRule | None
    values_count: int


@dataclass(frozen=True)
class RunView:
    summary: RunSummary
    against: RunSummary | None
    # Composites are not like for like when the compared run used other weights.
    weights_changed: bool
    trend_base_1m: TrendBase
    trend_base_3m: TrendBase
    factors: tuple[FactorView, ...]
    sectors: tuple[SectorView, ...]


def _difference(now: Decimal | None, before: Decimal | None) -> Decimal | None:
    return None if now is None or before is None else now - before


def _factor_rows(session: Session, run_id: int) -> dict[Factor, ResearchRunFactor]:
    return {
        row.factor: row
        for row in session.scalars(
            select(ResearchRunFactor).where(ResearchRunFactor.run_id == run_id)
        )
    }


def _value_rows(session: Session, run_id: int) -> dict[tuple[str, Factor], SectorFactorValue]:
    return {
        (row.sector_code, row.factor): row
        for row in session.scalars(
            select(SectorFactorValue).where(SectorFactorValue.run_id == run_id)
        )
    }


def _score_rows(session: Session, run_id: int) -> list[tuple[SectorScore, str]]:
    return [
        (score, name)
        for score, name in session.execute(
            select(SectorScore, Sector.name)
            .join(Sector, Sector.code == SectorScore.sector_code)
            .where(SectorScore.run_id == run_id)
            .order_by(Sector.sort_order, Sector.code)
        ).all()
    ]


_NO_BASE = {1: "No run a month before.", 3: "No run three months before."}


def _weighed(rows: Mapping[Factor, ResearchRunFactor]) -> dict[Factor, Decimal]:
    return {
        factor: row.weight
        for factor, row in rows.items()
        if row.status != FactorRunStatus.NOT_BUILT and row.weight > 0
    }


def _reader_methods(session: Session, run_id: int) -> set[str]:
    """The method labels a run's readers stored in their inputs, such as earnings' `annual/1`."""
    label = SectorFactorValue.inputs["method"].astext
    return set(
        session.scalars(
            select(label).where(SectorFactorValue.run_id == run_id, label.is_not(None)).distinct()
        )
    )


def _trend_base(
    session: Session,
    summary: RunSummary,
    weighed: Mapping[Factor, Decimal],
    months: int,
) -> tuple[TrendBase, dict[str, Decimal | None]]:
    """The base run and, when it is like for like, its composites by sector."""
    after = months_before(summary.taken_at.astimezone(IST).date(), months) + timedelta(days=1)
    base = session.scalars(
        select(ResearchRun)
        .where(ResearchRun.taken_at < datetime(after.year, after.month, after.day, tzinfo=IST))
        .order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc())
        .limit(1)
    ).first()
    if base is None:
        return TrendBase(months, None, _NO_BASE[months]), {}
    found = RunRef(base.id, base.taken_at)
    base_weighed = _weighed(_factor_rows(session, base.id))
    if base.method != summary.method:
        detail = "The runs use different scoring rules."
    elif _reader_methods(session, base.id) != _reader_methods(session, summary.id):
        detail = "The runs read a factor by different methods."
    elif base_weighed.keys() != weighed.keys():
        detail = "The runs weigh different factors."
    elif base_weighed != weighed:
        detail = "The runs give the factors different weights."
    else:
        composites = session.execute(
            select(SectorScore.sector_code, SectorScore.composite).where(
                SectorScore.run_id == base.id
            )
        ).all()
        return TrendBase(months, found, None), {code: value for code, value in composites}
    return TrendBase(months, found, detail), {}


def _trend(
    code: str, composite: Decimal | None, base: TrendBase, then: Mapping[str, Decimal | None]
) -> Trend:
    if base.detail is not None:
        return Trend(None, base.detail)
    if composite is None:
        return Trend(None, "No composite in this run.")
    before = then.get(code)
    if before is None:
        return Trend(None, "No composite in the earlier run.")
    return Trend(composite - before, None)


def _value_view(row: SectorFactorValue, before: SectorFactorValue | None) -> ValueView:
    clipped_from = None
    if row.raw is not None and row.center is not None and row.scale is not None:
        unclipped = zscore.unclipped_z(row.raw, row.center, row.scale)
        clipped_from = None if unclipped == row.z else unclipped
    previous_z = None if before is None else before.z
    return ValueView(
        factor=row.factor,
        status=row.status,
        detail=row.detail,
        inputs=parse_inputs(row.inputs),
        raw=row.raw,
        center=row.center,
        scale=row.scale,
        z=row.z,
        clipped_from=clipped_from,
        contribution=row.contribution,
        previous_raw=None if before is None else before.raw,
        previous_z=previous_z,
        z_change=_difference(row.z, previous_z),
    )


def run_view(session: Session, run_id: int, *, against: int | None) -> RunView:
    """A stored run, compared with another when asked. Reads only the run tables, never themes
    or series, so what a past run shows never changes.
    """
    ids: Sequence[int] = [run_id] if against is None else [run_id, against]
    summaries = {summary.id: summary for summary in _summaries(session, ResearchRun.id.in_(ids))}
    for wanted in ids:
        if wanted not in summaries:
            raise RunNotFoundError(f"no research run {wanted}")
    summary = summaries[run_id]
    factor_rows = _factor_rows(session, run_id)
    before_factors = {} if against is None else _factor_rows(session, against)
    values = _value_rows(session, run_id)
    before_values = {} if against is None else _value_rows(session, against)
    before_scores = (
        {} if against is None else {s.sector_code: s for s, _ in _score_rows(session, against)}
    )
    built = [factor for factor in Factor if factor_rows[factor].status != FactorRunStatus.NOT_BUILT]
    weighed = _weighed(factor_rows)
    base_1m, then_1m = _trend_base(session, summary, weighed, 1)
    base_3m, then_3m = _trend_base(session, summary, weighed, 3)
    factors = tuple(
        FactorView(
            factor=factor,
            name=BY_FACTOR[factor].name,
            raw_unit=BY_FACTOR[factor].raw_unit,
            weight=factor_rows[factor].weight,
            previous_weight=None if factor not in before_factors else before_factors[factor].weight,
            status=factor_rows[factor].status,
            z_kind=factor_rows[factor].z_kind,
            scale_rule=factor_rows[factor].scale_rule,
            values_count=factor_rows[factor].values_count,
        )
        for factor in Factor
    )
    sectors = []
    for score, name in _score_rows(session, run_id):
        code = score.sector_code
        before = before_scores.get(code)
        previous_composite = None if before is None else before.composite
        sectors.append(
            SectorView(
                sector_code=code,
                sector_name=name,
                composite=score.composite,
                weight_used=score.weight_used,
                factors_used=score.factors_used,
                partial=score.factors_used < summary.factors_weighted,
                previous_composite=previous_composite,
                composite_change=_difference(score.composite, previous_composite),
                trend_1m=_trend(code, score.composite, base_1m, then_1m),
                trend_3m=_trend(code, score.composite, base_3m, then_3m),
                stage=StageView(
                    value=score.stage,
                    detail=score.stage_detail,
                    week=score.stage_week,
                    rs_trend=score.rs_trend,
                    rs_trend_before=score.rs_trend_before,
                    rs_momentum=score.rs_momentum,
                    weeks_above=score.weeks_above,
                ),
                early=score.early,
                values=tuple(
                    _value_view(values[code, factor], before_values.get((code, factor)))
                    for factor in built
                ),
            )
        )
    return RunView(
        summary=summary,
        against=None if against is None else summaries[against],
        weights_changed=against is not None
        and any(view.previous_weight != view.weight for view in factors),
        trend_base_1m=base_1m,
        trend_base_3m=base_3m,
        factors=factors,
        sectors=tuple(sectors),
    )


def score_sectors(context: JobContext) -> int:
    """The monthly run. Writes nothing once any run, scheduled or taken by hand, exists in this
    IST month, so the first weekend takes it and a missed weekend is caught by the next.
    """
    first = context.started_at.astimezone(IST).date().replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    taken = context.session.scalar(
        select(ResearchRun.id)
        .where(
            ResearchRun.taken_at >= datetime(first.year, first.month, 1, tzinfo=IST),
            ResearchRun.taken_at < datetime(following.year, following.month, 1, tzinfo=IST),
        )
        .limit(1)
    )
    if taken is not None:
        return 0
    return take_run(context.session, now=context.started_at, job_run_id=context.run_id).rows_written
