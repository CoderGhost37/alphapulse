"""The universe screen for one research run (plan L5), computed when read.

The run gives the moment, the composites and the early flags. The allocation and screen
settings and the auditor concerns are those in force when read, so changing any of them
changes what is shown, never the run. Each Nifty 500 member walks the six steps in order and
stops at the first it fails, with the reason in words. The names that pass all six are the
shortlist: the top K per sector by company score among those that passed the quality gates.

A sector held at step 2 with no name on the shortlist cannot field a candidate, so the weights
are worked out again with that known (`allocation.Unfielded`): in concentrated mode it gets no
weight and the other held sectors share it. Its names still show where they stopped.
"""

import dataclasses
import decimal
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies import metrics, scores, sets
from alphapulse.models import (
    AuditLog,
    IndexMembership,
    Instrument,
    InstrumentSector,
    PriceBar,
    ResearchRun,
    Sector,
    UserSettings,
)
from alphapulse.models.enums import CapCategory, Timeframe
from alphapulse.scoring import allocation, zscore
from alphapulse.scoring.allocation import (
    Allocation,
    AllocationMode,
    AllocationSettings,
    Candidate,
    NoCandidate,
    Unfielded,
)
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.scoring.sector_index import PRECISION
from alphapulse.screen import gates
from alphapulse.screen.gates import Concern, GateCheck, GateOutcome, GateRule
from alphapulse.universe import caps
from alphapulse.universe.caps import Capture, Listed, Unlisted
from alphapulse.universe.importer import NIFTY_500
from alphapulse.universe.sectors import SECTORS

SETTINGS_KEY = "screen"
FLOOR_RANGE = (1, 1000)
OCF_YEARS_RANGE = (1, gates.OCF_YEARS)
TOP_K_RANGE = (1, 20)
LIMIT_RANGE = (Decimal("0.1"), Decimal(100))
DEFAULT_LIMIT = Decimal("4.0")
# The sectors the leverage gate applies to, each with its own limit.
LEVERAGE_SECTORS = tuple(sector.code for sector in SECTORS if not sets.is_financial(sector.code))
_WHOLE_TEXT = re.compile(r"[0-9]{1,4}")
_LIMIT_TEXT = re.compile(r"[0-9]{1,3}(\.[0-9]{1,2})?")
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
    ScreenStep.WITHIN_SECTOR: "Top K by company score",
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


def _default_limits() -> dict[str, Decimal]:
    return dict.fromkeys(LEVERAGE_SECTORS, DEFAULT_LIMIT)


def _whole(text: str, what: str, bounds: tuple[int, int], unit: str = "") -> int:
    value = text.strip()
    if not _WHOLE_TEXT.fullmatch(value) or not (bounds[0] <= int(value) <= bounds[1]):
        raise InvalidScreenSettingsError(
            f"{what} is {text!r}. Choose a whole number{unit} from {bounds[0]} to {bounds[1]}."
        )
    return int(value)


def _limit(sector_code: str, text: str) -> Decimal:
    value = text.strip()
    if not _LIMIT_TEXT.fullmatch(value) or not (LIMIT_RANGE[0] <= Decimal(value) <= LIMIT_RANGE[1]):
        raise InvalidScreenSettingsError(
            f"The liabilities to equity limit for {sector_code} is {text!r}. Choose a number "
            f"from {LIMIT_RANGE[0]} to {LIMIT_RANGE[1]} with at most 2 decimal places."
        )
    return Decimal(value)


@dataclass(frozen=True)
class ScreenSettings:
    """Liquidity floors in whole crore of median daily traded value, the quality gates and K."""

    large_mid_floor: int = 10
    small_floor: int = 25
    negative_ocf_gate: bool = True
    # Negative years, of the newest `gates.OCF_YEARS` stored, that drop a company.
    negative_ocf_years: int = 3
    leverage_gate: bool = True
    # Total liabilities to equity, by sector code, for each of `LEVERAGE_SECTORS`.
    leverage_limits: Mapping[str, Decimal] = field(default_factory=_default_limits)
    # Names kept per sector at step 6.
    top_k: int = 5

    @classmethod
    def parse(
        cls,
        *,
        large_mid_floor: str,
        small_floor: str,
        negative_ocf_gate: bool,
        negative_ocf_years: str,
        leverage_gate: bool,
        leverage_limits: Mapping[str, str],
        top_k: str,
    ) -> "ScreenSettings":
        unknown = sorted(set(leverage_limits) - set(LEVERAGE_SECTORS))
        missing = [code for code in LEVERAGE_SECTORS if code not in leverage_limits]
        if unknown or missing:
            raise InvalidScreenSettingsError(
                "Give one liabilities to equity limit for each non-financial sector."
                + (f" Not one: {', '.join(unknown)}." if unknown else "")
                + (f" Missing: {', '.join(missing)}." if missing else "")
            )
        return cls(
            large_mid_floor=_whole(
                large_mid_floor, "The floor for large and mid caps", FLOOR_RANGE, " of crore"
            ),
            small_floor=_whole(small_floor, "The floor for small caps", FLOOR_RANGE, " of crore"),
            negative_ocf_gate=negative_ocf_gate,
            negative_ocf_years=_whole(
                negative_ocf_years, "The count of negative cash flow years", OCF_YEARS_RANGE
            ),
            leverage_gate=leverage_gate,
            leverage_limits={
                code: _limit(code, leverage_limits[code]) for code in LEVERAGE_SECTORS
            },
            top_k=_whole(top_k, "K, the names kept per sector,", TOP_K_RANGE),
        )

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> "ScreenSettings":
        """Settings saved before a field existed take its default."""
        default = cls()
        limits = value.get("leverage_limits", {})
        return cls(
            large_mid_floor=int(value["large_mid_floor"]),
            small_floor=int(value["small_floor"]),
            negative_ocf_gate=bool(value.get("negative_ocf_gate", default.negative_ocf_gate)),
            negative_ocf_years=int(value.get("negative_ocf_years", default.negative_ocf_years)),
            leverage_gate=bool(value.get("leverage_gate", default.leverage_gate)),
            leverage_limits={
                code: Decimal(str(limits.get(code, DEFAULT_LIMIT))) for code in LEVERAGE_SECTORS
            },
            top_k=int(value.get("top_k", default.top_k)),
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "large_mid_floor": self.large_mid_floor,
            "small_floor": self.small_floor,
            "negative_ocf_gate": self.negative_ocf_gate,
            "negative_ocf_years": self.negative_ocf_years,
            "leverage_gate": self.leverage_gate,
            "leverage_limits": {code: f"{limit:f}" for code, limit in self.leverage_limits.items()},
            "top_k": self.top_k,
        }

    def floor(self, bucket: Bucket) -> int:
        return self.small_floor if bucket == Bucket.SMALL else self.large_mid_floor


def screen_settings(session: Session) -> ScreenSettings:
    """The settings Kushagra saved, or the plan's defaults when he has saved none."""
    found = session.get(UserSettings, SETTINGS_KEY)
    if found is None:
        return ScreenSettings()
    return ScreenSettings.from_json(found.value)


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
    # None when the allocation does not select the sector.
    held_as: Held | None
    # Percent, 2 places, as the allocation shows it. 0.00 for a concentrated sector that
    # cannot field a candidate.
    weight: Decimal | None
    # In the top N by composite or early, so its small caps can pass step 3.
    small_caps: bool
    # Why the sector is not held.
    detail: str | None
    # Set when the sector is held but no name in it reached the shortlist.
    no_candidate: Unfielded | None = None


@dataclass(frozen=True)
class CompanyRank:
    """A company's score against every member of its sector at the run's moment."""

    composite: Decimal | None
    partial: bool
    # 1 for the highest composite in the sector, ties by symbol. None without a composite.
    rank: int | None
    # Members of the sector with a composite.
    ranked: int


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
    # None when the name passed every step: it is on the shortlist.
    dropped_at: ScreenStep | None
    reason: str | None
    # Each gate's verdict, for a name that reached step 5.
    gates: tuple[GateCheck, ...] = ()
    # For a name that reached step 6.
    company: CompanyRank | None = None


@dataclass(frozen=True)
class StepCount:
    step: ScreenStep
    entered: int
    dropped: int
    passed: int


@dataclass(frozen=True)
class Screen:
    run_id: int
    taken_at: datetime
    day: date
    allocation: AllocationSettings
    # The run's sector weights with the sectors that cannot field a candidate known: the
    # weights the Sectors screen and the proposal show.
    weights: Allocation
    settings: ScreenSettings
    cap_list: Capture | None
    sectors: tuple[SectorRow, ...]
    steps: tuple[StepCount, ...]
    gates: tuple[GateRule, ...]
    concerns: tuple[Concern, ...]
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
            no_candidate=None if held_as is None or row is None else row.no_candidate,
        )
    return sectors


_BUCKETS: Mapping[CapCategory, Bucket] = {
    CapCategory.LARGE: Bucket.LARGE,
    CapCategory.MID: Bucket.MID,
    CapCategory.SMALL: Bucket.SMALL,
}


def bucket_of(state: Listed | Unlisted) -> Bucket:
    """A name's market-cap bucket from its place on the AMFI list in use."""
    if isinstance(state, Listed):
        return _BUCKETS[state.category]
    return Bucket.NOT_LOADED if state == Unlisted.NOT_LOADED else Bucket.NOT_IN_LIST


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
        dropped = sum(1 for name in names if name.dropped_at == step)
        steps.append(StepCount(step, entered, dropped, entered - dropped))
        entered -= dropped
    return tuple(steps)


def _gate_checks(
    row: NameRow, company: metrics.Company, settings: ScreenSettings, concern: Concern | None
) -> tuple[GateCheck, ...]:
    financial = sets.is_financial(row.sector_code)

    def judged(gate: gates.Gate, on: bool, check: Callable[[], GateCheck]) -> GateCheck:
        if not on:
            return GateCheck(gate, GateOutcome.OFF, "Off in the screen settings.")
        if financial:
            return GateCheck(gate, GateOutcome.EXEMPT, "Not applied to financials.")
        return check()

    return (
        judged(
            gates.Gate.NEGATIVE_OCF,
            settings.negative_ocf_gate,
            lambda: gates.negative_ocf(company, at_least=settings.negative_ocf_years),
        ),
        judged(
            gates.Gate.LEVERAGE,
            settings.leverage_gate,
            lambda: gates.leverage(
                company,
                limit=settings.leverage_limits[row.sector_code],
                sector_name=row.sector_name,
            ),
        ),
        gates.concern_check(concern),
    )


def _gated(row: NameRow, checks: tuple[GateCheck, ...]) -> NameRow:
    failed = [check.detail for check in checks if check.outcome == GateOutcome.FAILED]
    return dataclasses.replace(
        row,
        gates=checks,
        dropped_at=ScreenStep.QUALITY if failed else None,
        reason=" ".join(failed) or None,
    )


def _shortlist(
    rows: Sequence[NameRow],
    scored: scores.SectorCompanies,
    companies: Mapping[int, metrics.Company],
    top_k: int,
) -> list[NameRow]:
    """Keeps the `top_k` of `rows`, the names of one sector that passed the gates, by their
    rank among every member of the sector.
    """
    by_id = {company.instrument_id: company for company in scored.companies}
    ranked = sum(1 for company in scored.companies if company.rank is not None)
    ordered = sorted(
        (row for row in rows if by_id[row.instrument_id].rank is not None),
        key=lambda row: by_id[row.instrument_id].rank or 0,
    )
    kept = {row.instrument_id for row in ordered[:top_k]}
    found = []
    for row in rows:
        score = by_id[row.instrument_id]
        company = CompanyRank(score.composite, score.partial, score.rank, ranked)
        reason = None
        if score.composite is None or score.rank is None:
            statements = companies[row.instrument_id].statements
            reason = (
                f"No company score: none of the metrics weighed in {row.sector_name} has a Z "
                "for it"
                + (f" ({statements.reason})." if isinstance(statements, metrics.Missing) else ".")
            )
        elif row.instrument_id not in kept:
            reason = (
                f"Company score {_composite_text(score.composite)}, {_ordinal(score.rank)} of "
                f"{ranked} in {row.sector_name}. {top_k} names that passed the gates rank "
                f"higher, and the screen keeps {top_k} per sector."
            )
        found.append(
            dataclasses.replace(
                row,
                company=company,
                dropped_at=None if reason is None else ScreenStep.WITHIN_SECTOR,
                reason=reason,
            )
        )
    return found


_STOPPED_AT: Mapping[ScreenStep, str] = {
    ScreenStep.MARKET_CAP: "the market-cap bucket",
    ScreenStep.LIQUIDITY: "liquidity",
    ScreenStep.QUALITY: "the quality gates",
    ScreenStep.WITHIN_SECTOR: "the company score",
}


def _no_score(scored: scores.SectorCompanies) -> str | None:
    """Why no member of the sector can have a company score, or None when one can."""
    if any(company.rank is not None for company in scored.companies):
        return None
    name, members = scored.sector_name, len(scored.companies)
    weighed = [
        found for found in scored.metrics if found.entry.weight > 0 and found.spread is not None
    ]
    if not weighed:
        return f"the metric set for {name} weighs no metric that can score a company yet"
    most = max(found.with_value for found in weighed)
    if members < zscore.MIN_VALUES:
        return (
            f"no company in {name} can have a company score: it has {members} "
            f"{'member' if members == 1 else 'members'}, and a Z needs {zscore.MIN_VALUES}"
        )
    if most == 0:
        return (
            f"no company in {name} can have a company score: none of its {members} members has "
            "a value for any metric weighed"
        )
    if most < zscore.MIN_VALUES:
        return (
            f"no company in {name} can have a company score: at most {most} of its {members} "
            f"members have a value for any metric weighed, and a Z needs {zscore.MIN_VALUES}"
        )
    return (
        f"no company in {name} can have a company score: no metric weighed has a Z across its "
        f"{members} members"
    )


def _unfielded(
    sectors: Mapping[str, SectorRow],
    names: Sequence[NameRow],
    scored: Mapping[str, scores.SectorCompanies],
) -> dict[str, Unfielded]:
    """The held sectors with no name on the shortlist, each with why."""
    found = {}
    for code, sector in sectors.items():
        if sector.held_as is None:
            continue
        held = [name for name in names if name.sector_code == code]
        if any(name.dropped_at is None for name in held):
            continue
        no_score = _no_score(scored[code]) if code in scored else None
        if no_score is not None:
            found[code] = Unfielded(NoCandidate.NO_COMPANY_SCORE, no_score)
            continue
        stops = [
            f"{count} at {words}"
            for step, words in _STOPPED_AT.items()
            if (count := sum(1 for name in held if name.dropped_at == step))
        ]
        found[code] = Unfielded(
            NoCandidate.NONE_PASSED,
            f"no company in {sector.sector_name} passed the screen in this run"
            + (f" (of its {len(held)} members, {', '.join(stops)})" if stops else ""),
        )
    return found


def screen_run(session: Session, run_id: int) -> Screen:
    """All six steps for every Nifty 500 member on the run's IST date, in its current sector."""
    run = session.get(ResearchRun, run_id)
    if run is None:
        raise RunNotFoundError(f"no research run {run_id}")
    day = run.taken_at.astimezone(IST).date()
    candidates = allocation.run_candidates(session, run_id)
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
        bucket = bucket_of(state)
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

    # Steps 5 and 6 read the company data of every member of a held sector, since step 6
    # scores each name against its whole sector, and a held sector no member of which can be
    # scored cannot field a candidate.
    reached = {row.instrument_id: row for row in names if row.dropped_at is None}
    sector_members: dict[str, list[tuple[int, str | None, str]]] = {}
    for instrument_id, _, symbol, name, sector_code, _ in members:
        sector = sectors.get(sector_code)
        if sector is not None and sector.held_as is not None:
            sector_members.setdefault(sector_code, []).append((instrument_id, symbol, name))
    companies = {
        company.instrument_id: company
        for company in metrics.companies(
            session,
            [member[0] for held in sector_members.values() for member in held],
            run.taken_at,
        )
    }
    concerns = gates.concerns(session)
    for instrument_id, row in reached.items():
        checks = _gate_checks(row, companies[instrument_id], settings, concerns.get(instrument_id))
        reached[instrument_id] = _gated(row, checks)
    scored = {}
    for sector_code, held in sector_members.items():
        scored[sector_code] = scores.score_sector(
            sector_code,
            sectors[sector_code].sector_name,
            run.taken_at,
            [companies[instrument_id] for instrument_id, _, _ in held],
            {instrument_id: (symbol, name) for instrument_id, symbol, name in held},
        )
        passed = [
            row
            for row in reached.values()
            if row.sector_code == sector_code and row.dropped_at is None
        ]
        if passed:
            for row in _shortlist(passed, scored[sector_code], companies, settings.top_k):
                reached[row.instrument_id] = row
    names = [reached.get(row.instrument_id, row) for row in names]
    unfielded = _unfielded(sectors, names, scored)
    if unfielded:
        weights = allocation.allocate(
            session, taken_at=run.taken_at, candidates=candidates, unfielded=unfielded
        )
        sectors = _sectors(weights, candidates)

    return Screen(
        run_id=run.id,
        taken_at=run.taken_at,
        day=day,
        allocation=weights.settings,
        weights=weights,
        settings=settings,
        cap_list=classes.in_use,
        sectors=tuple(sectors.values()),
        steps=_counts(names),
        gates=gates.gate_rules(
            ocf_on=settings.negative_ocf_gate,
            ocf_at_least=settings.negative_ocf_years,
            leverage_on=settings.leverage_gate,
            concerns_set=len(concerns),
        ),
        concerns=tuple(concerns.values()),
        names=tuple(names),
    )
