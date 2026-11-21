"""Target sector weights from a research run's composites (the plan's "From Z-scores to sector
weights"). Computed when a run is read, with the settings in force then, and never stored: a
change of settings changes the weights shown, not the run.

Concentrated selects the top N sectors by composite, plus every early sector with a composite
above 0, weighs each by exp(lambda * z) and caps each at the sector cap. A selected sector that
cannot field a candidate (the screen shortlists no name in it) gets no weight, and the others
share its weight under the same cap; no other sector takes its place. Benchmark tilt weighs
every sector by its share of the Nifty 500's market cap times exp(lambda * z), kept between
half and twice that share, and keeps that weight for a sector that cannot field a candidate.
In both, a bounded weight is w = clip(t * raw, low, high) with the one t that makes the weights
sum to 100: the fixed point of setting each sector outside its bound at the bound and spreading
the rest over the free sectors in proportion to their raw weights.
"""

import decimal
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import AuditLog, Sector, SectorScore, UserSettings
from alphapulse.scoring import sector_index
from alphapulse.scoring.sector_index import PRECISION

SETTINGS_KEY = "allocation"
TOP_N_RANGE = (1, 24)
LAMBDA_MAX = Decimal(2)
CAP_RANGE = (5, 100)
TILT_LOW = Decimal("0.5")
TILT_HIGH = Decimal(2)
_HUNDRED = Decimal(100)
_CENT = Decimal("0.01")
_SHOWN = Decimal("0.0001")
_LAMBDA_TEXT = re.compile(r"\d(\.\d{1,2})?")


class AllocationMode(StrEnum):
    CONCENTRATED = "concentrated"
    BENCHMARK_TILT = "benchmark_tilt"


class Selection(StrEnum):
    TOP_N = "top_n"
    EARLY = "early"
    TOP_N_AND_EARLY = "top_n_and_early"


class Bound(StrEnum):
    LOW = "low"
    HIGH = "high"


class NoCandidate(StrEnum):
    """Why a selected sector cannot field a candidate."""

    # No member can have a company score, so no name can pass the screen's last step.
    NO_COMPANY_SCORE = "no_company_score"
    # Members can be scored, but none passed every step of the screen in this run.
    NONE_PASSED = "none_passed"


@dataclass(frozen=True)
class Unfielded:
    reason: NoCandidate
    # A clause in lower case, read after "no weight: ".
    detail: str


class InvalidAllocationError(ValueError):
    pass


@dataclass(frozen=True)
class AllocationSettings:
    mode: AllocationMode = AllocationMode.CONCENTRATED
    top_n: int = 6
    lam: Decimal = Decimal("0.50")
    # Percent.
    sector_cap: int = 30

    @classmethod
    def parse(
        cls, *, mode: AllocationMode, top_n: int, lam: str, sector_cap: int
    ) -> "AllocationSettings":
        if not TOP_N_RANGE[0] <= top_n <= TOP_N_RANGE[1]:
            raise InvalidAllocationError(
                f"N is {top_n}. Choose a whole number of sectors from 1 to 24."
            )
        text = lam.strip()
        if not _LAMBDA_TEXT.fullmatch(text) or Decimal(text) > LAMBDA_MAX:
            raise InvalidAllocationError(
                f"Lambda {lam!r} is not allowed. Use a number from 0 to 2 with at most 2 "
                "decimal places."
            )
        if not CAP_RANGE[0] <= sector_cap <= CAP_RANGE[1]:
            raise InvalidAllocationError(
                f"The sector cap is {sector_cap}%. Choose a whole percent from 5 to 100."
            )
        return cls(mode, top_n, Decimal(text).quantize(_CENT), sector_cap)

    def as_json(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "top_n": self.top_n,
            "lambda": f"{self.lam:f}",
            "sector_cap": self.sector_cap,
        }


def allocation_settings(session: Session) -> AllocationSettings:
    """The settings Kushagra saved, or the plan's defaults when he has saved none."""
    found = session.get(UserSettings, SETTINGS_KEY)
    if found is None:
        return AllocationSettings()
    stored = found.value
    return AllocationSettings(
        AllocationMode(stored["mode"]),
        int(stored["top_n"]),
        Decimal(stored["lambda"]),
        int(stored["sector_cap"]),
    )


def set_allocation_settings(
    session: Session, settings: AllocationSettings, *, now: datetime
) -> None:
    """Replace the settings in the caller's transaction. The same settings again change nothing."""
    before = allocation_settings(session)
    if before == settings:
        return
    value = settings.as_json()
    statement = insert(UserSettings).values(key=SETTINGS_KEY, value=value, updated_at=now)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[UserSettings.key], set_={"value": value, "updated_at": now}
        )
    )
    session.add(
        AuditLog(
            occurred_at=now,
            actor="user",
            action="set_allocation",
            entity_type="user_settings",
            entity_id=SETTINGS_KEY,
            before=before.as_json(),
            after=value,
        )
    )


@dataclass(frozen=True)
class Candidate:
    """A sector as its run stored it, in the funnel's order."""

    sector_code: str
    sector_name: str
    composite: Decimal | None
    early: bool


@dataclass(frozen=True)
class Row:
    sector_code: str
    sector_name: str
    composite: Decimal | None
    # exp(lambda * z), 4 places.
    exp_term: Decimal
    # The sector's percent of the Nifty 500's market cap, 4 places. Benchmark tilt only.
    benchmark_weight: Decimal | None
    # Percent, 2 places. The rows and `unallocated` sum to exactly 100.00.
    weight: Decimal
    bound: Bound | None
    # Why a concentrated book holds the sector. None in benchmark tilt.
    selected_as: Selection | None
    detail: str | None
    # Set when the sector cannot field a candidate: in concentrated mode its weight is then 0.
    no_candidate: Unfielded | None = None


@dataclass(frozen=True)
class Allocation:
    settings: AllocationSettings
    rows: tuple[Row, ...]
    # Percent, 2 places: what the cap leaves uninvested, held as cash, never forced.
    unallocated: Decimal
    # Why no sector has weight, when none has.
    detail: str | None


def run_candidates(session: Session, run_id: int) -> list[Candidate]:
    """Every sector the run scored, in the funnel's order."""
    return [
        Candidate(code, name, composite, early)
        for code, name, composite, early in session.execute(
            select(Sector.code, Sector.name, SectorScore.composite, SectorScore.early)
            .join(SectorScore, SectorScore.sector_code == Sector.code)
            .where(SectorScore.run_id == run_id)
            .order_by(Sector.sort_order, Sector.code)
        )
    ]


def _exp(lam: Decimal, z: Decimal) -> Decimal:
    with decimal.localcontext(prec=PRECISION):
        return (lam * z).exp()


def bounded(
    raw: Mapping[str, Decimal],
    low: Mapping[str, Decimal],
    high: Mapping[str, Decimal],
    total: Decimal = _HUNDRED,
) -> dict[str, Decimal]:
    """clip(t * raw, low, high) for the t that sums to `total`, or every high bound when the
    highs sum to less. Every raw weight is above 0 and the lows sum to less than `total`.
    """
    with decimal.localcontext(prec=PRECISION):
        if sum(high.values(), Decimal(0)) <= total:
            return dict(high)

        def at(t: Decimal) -> dict[str, Decimal]:
            return {key: min(max(t * raw[key], low[key]), high[key]) for key in raw}

        breaks = sorted(
            {Decimal(0)}
            | {low[key] / raw[key] for key in raw}
            | {high[key] / raw[key] for key in raw}
        )
        start = max(t for t in breaks if sum(at(t).values(), Decimal(0)) <= total)
        free = [key for key in raw if low[key] / raw[key] <= start < high[key] / raw[key]]
        if not free:
            return at(start)
        fixed = sum((value for key, value in at(start).items() if key not in free), Decimal(0))
        return at((total - fixed) / sum((raw[key] for key in free), Decimal(0)))


def largest_remainder(weights: Sequence[Decimal], total: Decimal = _HUNDRED) -> list[Decimal]:
    """Each weight to 2 places, rounded down, then a hundredth more to the largest remainders,
    earlier first on a tie, so the result sums to exactly `total`, a value with 2 places.
    """
    floors = [weight.quantize(_CENT, rounding=decimal.ROUND_FLOOR) for weight in weights]
    left = int((total - sum(floors, Decimal(0))) / _CENT)
    order = sorted(range(len(weights)), key=lambda i: (-(weights[i] - floors[i]), i))
    for i in order[: max(0, min(left, len(weights)))]:
        floors[i] += _CENT
    return floors


def _finish(
    settings: AllocationSettings,
    rows: Sequence[tuple[Row, Decimal]],
    unallocated: Decimal,
    skipped: Sequence[Row] = (),
    detail: str | None = None,
) -> Allocation:
    shown = largest_remainder([weight for _, weight in rows] + [unallocated])
    weighed = tuple(
        replace(row, weight=weight) for (row, _), weight in zip(rows, shown, strict=False)
    )
    nothing = Decimal(0).quantize(_CENT)
    listed = weighed + tuple(replace(row, weight=nothing) for row in skipped)
    return Allocation(settings, listed, shown[-1], detail)


def _bound(weight: Decimal, low: Decimal, high: Decimal) -> Bound | None:
    if weight == high:
        return Bound.HIGH
    if low > 0 and weight == low:
        return Bound.LOW
    return None


def by_composite(candidates: Sequence[Candidate]) -> list[Candidate]:
    """The sectors with a composite, highest first, ties in the funnel's order."""
    return sorted(
        (c for c in candidates if c.composite is not None), key=lambda c: -(c.composite or 0)
    )


def concentrated(
    settings: AllocationSettings,
    candidates: Sequence[Candidate],
    unfielded: Mapping[str, Unfielded] | None = None,
) -> Allocation:
    """The top N sectors by composite, ties in the funnel's order, plus every early sector with
    a composite above 0. A sector without a composite is never selected. A selected sector in
    `unfielded` is listed with no weight, after the others.
    """
    unfielded = unfielded or {}
    ranked = by_composite(candidates)
    top = {c.sector_code for c in ranked[: settings.top_n]}
    chosen = [c for c in ranked if c.sector_code in top or (c.early and (c.composite or 0) > 0)]
    if not chosen:
        return Allocation(settings, (), _HUNDRED.quantize(_CENT), "No sector has a composite.")
    terms = {c.sector_code: _exp(settings.lam, c.composite or Decimal(0)) for c in chosen}
    fielded = {code: term for code, term in terms.items() if code not in unfielded}
    cap = Decimal(settings.sector_cap)
    weights = bounded(fielded, dict.fromkeys(fielded, Decimal(0)), dict.fromkeys(fielded, cap))
    unallocated = max(Decimal(0), _HUNDRED - cap * len(fielded))
    rows = []
    skipped = []
    for c in chosen:
        in_top = c.sector_code in top
        early = c.early and (c.composite or 0) > 0
        selection = (
            Selection.TOP_N_AND_EARLY
            if in_top and early
            else Selection.TOP_N
            if in_top
            else Selection.EARLY
        )
        missing = unfielded.get(c.sector_code)
        weight = Decimal(0) if missing else weights[c.sector_code]
        row = Row(
            sector_code=c.sector_code,
            sector_name=c.sector_name,
            composite=c.composite,
            exp_term=terms[c.sector_code].quantize(_SHOWN),
            benchmark_weight=None,
            weight=Decimal(0),
            bound=None if missing else _bound(weight, Decimal(0), cap),
            selected_as=selection,
            detail=None if missing is None else f"No weight: {missing.detail}.",
            no_candidate=missing,
        )
        if missing:
            skipped.append(row)
        else:
            rows.append((row, weight))
    rows.sort(key=lambda pair: -pair[1])
    detail = (
        None
        if rows
        else "No selected sector can field a candidate, so the whole book is unallocated."
    )
    return _finish(settings, rows, unallocated, skipped, detail)


def benchmark_tilt(
    settings: AllocationSettings,
    candidates: Sequence[Candidate],
    benchmark: Mapping[str, Decimal],
    unfielded: Mapping[str, Unfielded] | None = None,
) -> Allocation:
    """Every sector, weighed by its benchmark percent times exp(lambda * z) and kept between
    `TILT_LOW` and `TILT_HIGH` times the benchmark. A sector without a composite counts its Z as
    0. The sector cap does not apply. A sector in `unfielded` keeps its weight, since the book
    follows the index, and says why nothing can fill it.
    """
    unfielded = unfielded or {}
    if not benchmark:
        return Allocation(
            settings,
            (),
            _HUNDRED.quantize(_CENT),
            "No Nifty 500 member has a weight and a close on the run's date, so there are no "
            "benchmark weights.",
        )
    zero = Decimal(0)
    terms = {c.sector_code: _exp(settings.lam, c.composite or zero) for c in candidates}
    held = [c.sector_code for c in candidates if benchmark.get(c.sector_code, zero) > 0]
    with decimal.localcontext(prec=PRECISION):
        weights = bounded(
            {code: benchmark[code] * terms[code] for code in held},
            {code: benchmark[code] * TILT_LOW for code in held},
            {code: benchmark[code] * TILT_HIGH for code in held},
        )
    rows = []
    for c in candidates:
        share = benchmark.get(c.sector_code, zero)
        weight = weights.get(c.sector_code, zero)
        missing = unfielded.get(c.sector_code) if share > 0 else None
        notes = []
        if share == 0:
            notes.append("No member with a weight and a close on the run's date.")
        elif c.composite is None:
            notes.append("No composite in this run, so its Z counts as 0.")
        if missing is not None:
            notes.append(
                f"Keeps its weight, as benchmark tilt follows the index, though nothing can be "
                f"shortlisted: {missing.detail}."
            )
        row = Row(
            sector_code=c.sector_code,
            sector_name=c.sector_name,
            composite=c.composite,
            exp_term=terms[c.sector_code].quantize(_SHOWN),
            benchmark_weight=share.quantize(_SHOWN),
            weight=zero,
            bound=None if share == 0 else _bound(weight, share * TILT_LOW, share * TILT_HIGH),
            selected_as=None,
            detail=" ".join(notes) or None,
            no_candidate=missing,
        )
        rows.append((row, weight))
    rows.sort(key=lambda pair: -pair[1])
    return _finish(settings, rows, zero)


def benchmark_weights(session: Session, at: datetime) -> dict[str, Decimal]:
    """Each sector's percent of the Nifty 500's market cap at `at`, unrounded: the sum of units
    times close over its members with units and a close on the IST date (`sector_index` rules).
    A sector with no such member is left out. Empty when no member has both.
    """
    held = sector_index.basket(session, at=at)
    day = at.astimezone(IST).date()
    priced = [member for member in held.members if member.units is not None]
    closes = sector_index.member_closes(
        session, [member.instrument_id for member in priced], [day]
    )[day]
    caps: dict[str, Decimal] = {}
    with decimal.localcontext(prec=PRECISION):
        for member in priced:
            if member.units is not None and member.instrument_id in closes:
                value = member.units * closes[member.instrument_id].close
                caps[member.sector_code] = caps.get(member.sector_code, Decimal(0)) + value
        total = sum(caps.values(), Decimal(0))
        if total == 0:
            return {}
        return {code: cap * _HUNDRED / total for code, cap in caps.items()}


def allocate(
    session: Session,
    *,
    taken_at: datetime,
    candidates: Sequence[Candidate],
    unfielded: Mapping[str, Unfielded] | None = None,
) -> Allocation:
    """A run's weights under the settings in force now. Benchmark tilt reads the members' closes
    on the run's IST date, so a close stored after the run can move it. The screen says which
    sectors are `unfielded`; `screen.funnel.screen_run` gives the weights with them applied.
    """
    settings = allocation_settings(session)
    if settings.mode == AllocationMode.CONCENTRATED:
        return concentrated(settings, candidates, unfielded)
    return benchmark_tilt(settings, candidates, benchmark_weights(session, taken_at), unfielded)
