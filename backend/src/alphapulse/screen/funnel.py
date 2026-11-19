"""The universe screen for one research run (plan L5, steps 1 to 4), computed when read.

The run gives the moment, the composites and the early flags. The allocation and screen
settings are those in force when read, so changing either changes what is shown, never the
run. Each Nifty 500 member walks the steps in order and stops at the first it fails, with the
reason in words. Steps 5 and 6 are listed with what they need and drop no one yet.
"""

import decimal
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import (
    AuditLog,
    IndexMembership,
    Instrument,
    InstrumentSector,
    PriceBar,
    ResearchRun,
    Sector,
    SectorScore,
    UserSettings,
)
from alphapulse.models.enums import CapCategory, Timeframe
from alphapulse.scoring import allocation
from alphapulse.scoring.allocation import AllocationMode, AllocationSettings, Candidate
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.scoring.sector_index import PRECISION
from alphapulse.universe import caps
from alphapulse.universe.caps import Capture, Listed, Unlisted
from alphapulse.universe.importer import NIFTY_500

SETTINGS_KEY = "screen"
FLOOR_RANGE = (1, 1000)
_FLOOR_TEXT = re.compile(r"[0-9]{1,4}")
# The median is over this many daily bars, all within `WINDOW_DAYS` calendar days ending on the
# run's IST date.
SESSIONS = 20
WINDOW_DAYS = 40
_RUPEES_PER_CRORE = Decimal(10**7)


class ScreenStep(StrEnum):
    NIFTY_500 = "nifty_500"
    SECTORS = "sectors"
    MARKET_CAP = "market_cap"
    LIQUIDITY = "liquidity"
    QUALITY = "quality"
    WITHIN_SECTOR = "within_sector"


STEP_NAMES: Mapping[ScreenStep, str] = {
    ScreenStep.NIFTY_500: "Nifty 500 on the run's date",
    ScreenStep.SECTORS: "Selected sectors",
    ScreenStep.MARKET_CAP: "Market-cap bucket",
    ScreenStep.LIQUIDITY: "Liquidity",
    ScreenStep.QUALITY: "Quality gates",
    ScreenStep.WITHIN_SECTOR: "Within-sector score",
}
NOT_BUILT: Mapping[ScreenStep, str] = {
    ScreenStep.QUALITY: "Five years of operating cash flow, promoter pledge and debt to equity for "
    "every member (only income statements are stored now), a debt limit per sector, and "
    "auditor concerns entered by hand.",
    ScreenStep.WITHIN_SECTOR: "The L4 metric sets, one per sector starting with 8 sectors, and the "
    "Tier A metrics computed from fundamentals, then the top K per sector (default 5).",
}


class Bucket(StrEnum):
    LARGE = "large"
    MID = "mid"
    SMALL = "small"
    # A list is in use and the member's ISIN is not on it.
    NOT_IN_LIST = "not_in_list"
    # No list had been captured by the run's moment.
    NOT_LOADED = "not_loaded"


class Held(StrEnum):
    """Why the allocation holds a sector."""

    TOP_N = "top_n"
    EARLY = "early"
    TOP_N_AND_EARLY = "top_n_and_early"
    BENCHMARK_TILT = "benchmark_tilt"


class InvalidScreenSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class ScreenSettings:
    """Liquidity floors, whole crore of median daily traded value."""

    large_mid_floor: int = 10
    small_floor: int = 25

    @classmethod
    def parse(cls, *, large_mid_floor: str, small_floor: str) -> "ScreenSettings":
        floors = []
        for label, text in (("large and mid caps", large_mid_floor), ("small caps", small_floor)):
            value = text.strip()
            if not _FLOOR_TEXT.fullmatch(value) or not (
                FLOOR_RANGE[0] <= int(value) <= FLOOR_RANGE[1]
            ):
                raise InvalidScreenSettingsError(
                    f"The floor for {label} is {text!r}. Choose a whole number of crore from 1 "
                    "to 1000."
                )
            floors.append(int(value))
        return cls(*floors)

    def as_json(self) -> dict[str, Any]:
        return {"large_mid_floor": self.large_mid_floor, "small_floor": self.small_floor}

    def floor(self, bucket: Bucket) -> int:
        return self.small_floor if bucket == Bucket.SMALL else self.large_mid_floor


def screen_settings(session: Session) -> ScreenSettings:
    """The settings Kushagra saved, or the plan's floors when he has saved none."""
    found = session.get(UserSettings, SETTINGS_KEY)
    if found is None:
        return ScreenSettings()
    return ScreenSettings(int(found.value["large_mid_floor"]), int(found.value["small_floor"]))


def set_screen_settings(session: Session, settings: ScreenSettings, *, now: datetime) -> None:
    """Replace the settings in the caller's transaction. The same settings again change nothing."""
    before = screen_settings(session)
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
            action="set_screen",
            entity_type="user_settings",
            entity_id=SETTINGS_KEY,
            before=before.as_json(),
            after=value,
        )
    )


@dataclass(frozen=True)
class Liquidity:
    # Daily bars in the window, counting at most `SESSIONS`.
    sessions: int
    last_session: date | None
    # Crore, exact. None with fewer than `SESSIONS` bars in the window.
    median: Decimal | None


def _ist_midnight(day: date) -> datetime:
    return datetime.combine(day, time(), IST)


def liquidity(session: Session, instrument_ids: Collection[int], day: date) -> dict[int, Liquidity]:
    """Each instrument's median daily traded value (close times volume, in crore) over its
    latest `SESSIONS` bars on or before `day`, when that many fall within `WINDOW_DAYS`
    calendar days ending on it. An instrument with no bar there is left out.
    """
    if not instrument_ids:
        return {}
    ranked = (
        select(
            PriceBar.instrument_id,
            PriceBar.starts_at,
            PriceBar.close,
            PriceBar.volume,
            func.row_number()
            .over(partition_by=PriceBar.instrument_id, order_by=PriceBar.starts_at.desc())
            .label("newest"),
        )
        .where(
            PriceBar.instrument_id.in_(instrument_ids),
            PriceBar.timeframe == Timeframe.DAY,
            PriceBar.starts_at >= _ist_midnight(day - timedelta(days=WINDOW_DAYS - 1)),
            PriceBar.starts_at < _ist_midnight(day + timedelta(days=1)),
        )
        .subquery()
    )
    bars: dict[int, list[tuple[datetime, Decimal]]] = {}
    with decimal.localcontext(prec=PRECISION):
        for instrument_id, starts_at, close, volume in session.execute(
            select(ranked.c.instrument_id, ranked.c.starts_at, ranked.c.close, ranked.c.volume)
            .where(ranked.c.newest <= SESSIONS)
            .order_by(ranked.c.instrument_id, ranked.c.starts_at.desc())
        ):
            value = close * volume / _RUPEES_PER_CRORE
            bars.setdefault(instrument_id, []).append((starts_at, value))
        found = {}
        for instrument_id, held in bars.items():
            values = sorted(value for _, value in held)
            middle = len(values) // 2
            median = (
                ((values[middle - 1] + values[middle]) / 2).normalize()
                if len(values) == SESSIONS
                else None
            )
            found[instrument_id] = Liquidity(len(values), held[0][0].astimezone(IST).date(), median)
    return found


@dataclass(frozen=True)
class SectorRow:
    sector_code: str
    sector_name: str
    composite: Decimal | None
    # 1 for the highest composite, ties in the funnel's order. None without a composite.
    rank: int | None
    early: bool
    # None when the allocation gives the sector no weight.
    held_as: Held | None
    # Percent, 2 places, as the allocation shows it.
    weight: Decimal | None
    # In the top N by composite or early, so its small caps can pass step 3.
    small_caps: bool
    # Why the sector is not held.
    detail: str | None


@dataclass(frozen=True)
class NameRow:
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    bucket: Bucket
    amfi_rank: int | None
    liquidity: Liquidity
    # None when the name passed every built step.
    dropped_at: ScreenStep | None
    reason: str | None


@dataclass(frozen=True)
class StepCount:
    step: ScreenStep
    built: bool
    entered: int
    # None for a step not built yet.
    dropped: int | None
    passed: int | None
    needs: str | None


@dataclass(frozen=True)
class Screen:
    run_id: int
    taken_at: datetime
    day: date
    allocation: AllocationSettings
    settings: ScreenSettings
    cap_list: Capture | None
    sectors: tuple[SectorRow, ...]
    steps: tuple[StepCount, ...]
    names: tuple[NameRow, ...]


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _composite_text(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'), rounding=decimal.ROUND_HALF_UP):+f}"


def _sectors(found: allocation.Allocation, candidates: Sequence[Candidate]) -> dict[str, SectorRow]:
    settings = found.settings
    ranks = {c.sector_code: n for n, c in enumerate(allocation.by_composite(candidates), start=1)}
    rows = {row.sector_code: row for row in found.rows}
    sectors = {}
    for c in candidates:
        rank = ranks.get(c.sector_code)
        row = rows.get(c.sector_code)
        held_as: Held | None = None
        detail: str | None = None
        if settings.mode == AllocationMode.BENCHMARK_TILT:
            if row is not None and (row.benchmark_weight or 0) > 0:
                held_as = Held.BENCHMARK_TILT
            else:
                why = (row.detail if row is not None else found.detail) or "No weight."
                detail = f"Benchmark tilt gives {c.sector_name} no weight. {why}"
        elif row is not None and row.selected_as is not None:
            held_as = Held(row.selected_as.value)
        elif c.composite is None or rank is None:
            detail = f"{c.sector_name} has no composite in this run, so no weight."
        else:
            early = (
                f"early but its composite is {_composite_text(c.composite)}, not above 0"
                if c.early
                else "not early"
            )
            detail = (
                f"{c.sector_name} is {_ordinal(rank)} by composite "
                f"({_composite_text(c.composite)}), outside the top {settings.top_n}, and "
                f"{early}, so it has no weight."
            )
        sectors[c.sector_code] = SectorRow(
            sector_code=c.sector_code,
            sector_name=c.sector_name,
            composite=c.composite,
            rank=rank,
            early=c.early,
            held_as=held_as,
            weight=None if held_as is None or row is None else row.weight,
            small_caps=c.early or (rank is not None and rank <= settings.top_n),
            detail=detail,
        )
    return sectors


_BUCKETS: Mapping[CapCategory, Bucket] = {
    CapCategory.LARGE: Bucket.LARGE,
    CapCategory.MID: Bucket.MID,
    CapCategory.SMALL: Bucket.SMALL,
}
_BUCKET_WORDS: Mapping[Bucket, str] = {
    Bucket.LARGE: "large caps",
    Bucket.MID: "mid caps",
    Bucket.SMALL: "small caps",
}


def _crore_text(value: Decimal) -> str:
    # Rounded down, so a median just below a floor never reads as the floor itself.
    return f"₹{value.quantize(Decimal('0.01'), rounding=decimal.ROUND_DOWN):,f} crore"


def _drop(
    sector_name: str,
    sector: SectorRow | None,
    bucket: Bucket,
    listed: Listed | None,
    found: Liquidity,
    *,
    screen: ScreenSettings,
    top_n: int,
    cap_list: Capture | None,
    day: date,
) -> tuple[ScreenStep, str] | None:
    if sector is None:
        return ScreenStep.SECTORS, f"{sector_name} was not scored in this run."
    if sector.held_as is None:
        return ScreenStep.SECTORS, sector.detail or f"{sector_name} has no weight."
    if bucket == Bucket.NOT_LOADED:
        return ScreenStep.MARKET_CAP, "No AMFI market-cap list had been loaded by the run's moment."
    if bucket == Bucket.NOT_IN_LIST and cap_list is not None:
        return ScreenStep.MARKET_CAP, (
            f"Not on the AMFI list in use (six months to {cap_list.period_end:%d %b %Y}), so it "
            "has no market-cap bucket."
        )
    if bucket == Bucket.SMALL and not sector.small_caps and listed is not None:
        return ScreenStep.MARKET_CAP, (
            f"Small cap (AMFI rank {listed.rank}) in {sector.sector_name}, which is neither in "
            f"the top {top_n} sectors by composite nor early."
        )
    if found.median is None:
        return ScreenStep.LIQUIDITY, (
            f"Not enough recent trading: {found.sessions} sessions in the {WINDOW_DAYS} days to "
            f"{day:%d %b %Y}, {SESSIONS} needed."
        )
    floor = screen.floor(bucket)
    if found.median < floor:
        return ScreenStep.LIQUIDITY, (
            f"Median traded value {_crore_text(found.median)} over the last {SESSIONS} sessions "
            f"is below the ₹{floor} crore floor for {_BUCKET_WORDS[bucket]}."
        )
    return None


def _counts(names: Sequence[NameRow]) -> tuple[StepCount, ...]:
    entered = len(names)
    steps = []
    for step in ScreenStep:
        if step in NOT_BUILT:
            steps.append(StepCount(step, False, entered, None, None, NOT_BUILT[step]))
            continue
        dropped = sum(1 for name in names if name.dropped_at == step)
        steps.append(StepCount(step, True, entered, dropped, entered - dropped, None))
        entered -= dropped
    return tuple(steps)


def screen_run(session: Session, run_id: int) -> Screen:
    """Steps 1 to 4 for every Nifty 500 member on the run's IST date, in its current sector."""
    run = session.get(ResearchRun, run_id)
    if run is None:
        raise RunNotFoundError(f"no research run {run_id}")
    day = run.taken_at.astimezone(IST).date()
    candidates = [
        Candidate(code, name, composite, early)
        for code, name, composite, early in session.execute(
            select(Sector.code, Sector.name, SectorScore.composite, SectorScore.early)
            .join(SectorScore, SectorScore.sector_code == Sector.code)
            .where(SectorScore.run_id == run_id)
            .order_by(Sector.sort_order, Sector.code)
        )
    ]
    weights = allocation.allocate(session, taken_at=run.taken_at, candidates=candidates)
    sectors = _sectors(weights, candidates)
    settings = screen_settings(session)
    members = session.execute(
        select(
            Instrument.id,
            Instrument.isin,
            Instrument.symbol,
            Instrument.name,
            Sector.code,
            Sector.name,
        )
        .join(IndexMembership, IndexMembership.instrument_id == Instrument.id)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .join(Sector, Sector.code == InstrumentSector.sector_code)
        .where(
            IndexMembership.index_code == NIFTY_500,
            IndexMembership.valid_from <= day,
            or_(IndexMembership.valid_to.is_(None), IndexMembership.valid_to > day),
        )
        .order_by(Sector.sort_order, Instrument.name, Instrument.id)
    ).all()
    classes = caps.cap_classes(session, at=run.taken_at, isins=[row.isin for row in members])
    traded = liquidity(session, [row.id for row in members], day)
    names = []
    for instrument_id, isin, symbol, name, sector_code, sector_name in members:
        state = classes.state(isin)
        listed = state if isinstance(state, Listed) else None
        if listed is not None:
            bucket = _BUCKETS[listed.category]
        else:
            bucket = Bucket.NOT_LOADED if state == Unlisted.NOT_LOADED else Bucket.NOT_IN_LIST
        found = traded.get(instrument_id, Liquidity(0, None, None))
        dropped = _drop(
            sector_name,
            sectors.get(sector_code),
            bucket,
            listed,
            found,
            screen=settings,
            top_n=weights.settings.top_n,
            cap_list=classes.in_use,
            day=day,
        )
        names.append(
            NameRow(
                instrument_id=instrument_id,
                isin=isin,
                symbol=symbol,
                name=name,
                sector_code=sector_code,
                sector_name=sector_name,
                bucket=bucket,
                amfi_rank=None if listed is None else listed.rank,
                liquidity=found,
                dropped_at=None if dropped is None else dropped[0],
                reason=None if dropped is None else dropped[1],
            )
        )
    return Screen(
        run_id=run.id,
        taken_at=run.taken_at,
        day=day,
        allocation=weights.settings,
        settings=settings,
        cap_list=classes.in_use,
        sectors=tuple(sectors.values()),
        steps=_counts(names),
        names=tuple(names),
    )
