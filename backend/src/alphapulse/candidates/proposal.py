"""The portfolio proposal (the plan's optional final step), computed when read and never stored.

A research run's sector weights, under the allocation settings in force and with the sectors
that cannot field a candidate known (the screen's weights), are split over the names chosen in
each held sector: Kushagra's candidate and watchlist names, or the run's
shortlist as a preview before he decides. Within a sector each name weighs equally or in
proportion to exp(company composite), and a name over the stock cap is held at it with the
excess spread over the rest of its sector by the same weighting. A sector is held at the sector
cap. What a sector cannot place is unallocated with its reason, and never moves to another
sector: the sector weights are the run's decision.
"""

import decimal
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.candidates.board import RunRef
from alphapulse.candidates.decisions import newest_run_id
from alphapulse.companies import scores
from alphapulse.models import (
    AuditLog,
    Candidate,
    Instrument,
    InstrumentSector,
    ResearchRun,
    Sector,
    UserSettings,
)
from alphapulse.models.enums import CandidateState
from alphapulse.scoring import allocation
from alphapulse.scoring.allocation import Allocation, AllocationSettings
from alphapulse.scoring.runs import RunNotFoundError
from alphapulse.scoring.sector_index import PRECISION
from alphapulse.screen import funnel
from alphapulse.screen.funnel import Bucket
from alphapulse.universe import caps

SETTINGS_KEY = "proposal"
STOCK_CAP_RANGE = (1, 100)
SECTOR_CAP_RANGE = (5, 100)
MIX_RANGE = (0, 100)
_WHOLE_TEXT = re.compile(r"[0-9]{1,3}")
_HUNDRED = Decimal(100)
_CENT = Decimal("0.01")
_SHOWN = Decimal("0.0001")
# The buckets a target mix names, in the order the mix is shown.
MIX_BUCKETS = (Bucket.LARGE, Bucket.MID, Bucket.SMALL)
CHOSEN_STATES = (CandidateState.CANDIDATE, CandidateState.WATCHLIST)


class StockWeighting(StrEnum):
    EQUAL = "equal"
    SCORE = "score"


class ProposalSource(StrEnum):
    CANDIDATES = "candidates"
    SHORTLIST = "shortlist"


class Shortfall(StrEnum):
    """Why part of the book is unallocated."""

    # The run's sector weights leave cash.
    RUN = "run"
    SECTOR_CAP = "sector_cap"
    STOCK_CAP = "stock_cap"
    # A held sector with no chosen name.
    NO_NAME = "no_name"


class Waiting(StrEnum):
    """The parts of the plan's proposal that need holdings, which are not built yet."""

    DRIFT = "drift"
    REVIEW_THESIS = "review_thesis"


WAITING: Mapping[Waiting, str] = {
    Waiting.DRIFT: (
        "Drift from target: these weights against your holdings, feeding the allocation drift "
        "rule. Waits for holdings (main plan items 10 and 11)."
    ),
    Waiting.REVIEW_THESIS: (
        "Review the thesis: a holding in a sector the run scores low gets a proposal to review "
        "its thesis, never a sell suggestion. Waits for holdings (main plan items 10 and 11)."
    ),
}


class InvalidProposalSettingsError(ValueError):
    pass


def _whole(text: str, what: str, bounds: tuple[int, int]) -> int:
    value = text.strip()
    if not _WHOLE_TEXT.fullmatch(value) or not (bounds[0] <= int(value) <= bounds[1]):
        raise InvalidProposalSettingsError(
            f"{what} is {text!r}. Choose a whole percent from {bounds[0]} to {bounds[1]}."
        )
    return int(value)


@dataclass(frozen=True)
class MixTarget:
    """Whole percents of the invested part that sum to 100."""

    large: int
    mid: int
    small: int

    def of(self, bucket: Bucket) -> int | None:
        return {Bucket.LARGE: self.large, Bucket.MID: self.mid, Bucket.SMALL: self.small}.get(
            bucket
        )

    def as_json(self) -> dict[str, int]:
        return {"large": self.large, "mid": self.mid, "small": self.small}


@dataclass(frozen=True)
class ProposalSettings:
    stock_weighting: StockWeighting = StockWeighting.EQUAL
    # Whole percents of the book.
    stock_cap: int = 8
    sector_cap: int = 30
    # Off unless set: shown beside the proposal's mix, never enforced.
    mix_target: MixTarget | None = None

    @classmethod
    def parse(
        cls,
        *,
        stock_weighting: StockWeighting,
        stock_cap: str,
        sector_cap: str,
        mix_target: tuple[str, str, str] | None,
    ) -> "ProposalSettings":
        target = None
        if mix_target is not None:
            large, mid, small = (
                _whole(text, f"The {words} target", MIX_RANGE)
                for text, words in zip(
                    mix_target, ("large cap", "mid cap", "small cap"), strict=True
                )
            )
            if large + mid + small != 100:
                raise InvalidProposalSettingsError(
                    f"The target mix sums to {large + mid + small}%. Make large, mid and small "
                    "caps sum to 100%."
                )
            target = MixTarget(large, mid, small)
        return cls(
            stock_weighting=stock_weighting,
            stock_cap=_whole(stock_cap, "The stock cap", STOCK_CAP_RANGE),
            sector_cap=_whole(sector_cap, "The sector cap", SECTOR_CAP_RANGE),
            mix_target=target,
        )

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> "ProposalSettings":
        target = value.get("mix_target")
        return cls(
            stock_weighting=StockWeighting(value["stock_weighting"]),
            stock_cap=int(value["stock_cap"]),
            sector_cap=int(value["sector_cap"]),
            mix_target=None
            if target is None
            else MixTarget(int(target["large"]), int(target["mid"]), int(target["small"])),
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "stock_weighting": self.stock_weighting.value,
            "stock_cap": self.stock_cap,
            "sector_cap": self.sector_cap,
            "mix_target": None if self.mix_target is None else self.mix_target.as_json(),
        }


def proposal_settings(session: Session) -> ProposalSettings:
    """The settings Kushagra saved, or the plan's defaults when he has saved none."""
    found = session.get(UserSettings, SETTINGS_KEY)
    if found is None:
        return ProposalSettings()
    return ProposalSettings.from_json(found.value)


def set_proposal_settings(session: Session, settings: ProposalSettings, *, now: datetime) -> None:
    """Replace the settings in the caller's transaction. The same settings again change nothing."""
    before = proposal_settings(session)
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
            action="set_proposal",
            entity_type="user_settings",
            entity_id=SETTINGS_KEY,
            before=before.as_json(),
            after=value,
        )
    )


@dataclass(frozen=True)
class Name:
    """A chosen company, in its current sector, as known at the run's moment."""

    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str
    # The company score against its sector at the run's moment (L4). None without one.
    composite: Decimal | None
    bucket: Bucket

    @property
    def label(self) -> str:
        return self.symbol or self.name


@dataclass(frozen=True)
class StockRow:
    name: Name
    # The weighting term, 4 places: exp(composite), or for a name without a composite the mean
    # of its sector's terms. None under equal weighting.
    term: Decimal | None
    # Percent of the book, 2 places. A sector's rows sum to exactly what it places.
    weight: Decimal
    capped: bool
    detail: str | None


@dataclass(frozen=True)
class SectorRow:
    sector_code: str
    sector_name: str
    # The run's sector weight, 2 places, as the allocation shows it.
    run_weight: Decimal
    # What the sector places over its names, 2 places.
    weight: Decimal
    # Held at the sector cap.
    capped: bool
    stocks: tuple[StockRow, ...]


@dataclass(frozen=True)
class Unallocated:
    shortfall: Shortfall
    # None for the run's own cash.
    sector_code: str | None
    sector_name: str | None
    # Percent of the book, 2 places.
    weight: Decimal
    detail: str


@dataclass(frozen=True)
class Outside:
    """A chosen name in a sector the run gives no weight."""

    name: Name
    detail: str


@dataclass(frozen=True)
class MixRow:
    bucket: Bucket
    # Percent of the book, 2 places.
    weight: Decimal
    # Percent of the invested part, 2 places, summing to exactly 100.00 over the rows. None
    # when nothing is invested.
    share: Decimal | None
    target: int | None
    # Share less target, in percentage points. None without both.
    gap: Decimal | None


@dataclass(frozen=True)
class Proposal:
    run: RunRef | None
    source: ProposalSource
    settings: ProposalSettings
    allocation: AllocationSettings
    # Largest run weight first.
    sectors: tuple[SectorRow, ...]
    # The stock weights and `unallocated` sum to exactly 100.00.
    invested: Decimal
    unallocated: Decimal
    # The parts of `unallocated`, each with its reason. They sum to exactly `unallocated`.
    shortfalls: tuple[Unallocated, ...]
    outside: tuple[Outside, ...]
    mix: tuple[MixRow, ...]
    # Why there are no sectors, when there are none.
    detail: str | None


def _percent(value: Decimal) -> str:
    return f"{value:.2f}%"


_NO_NAME: Mapping[ProposalSource, str] = {
    ProposalSource.CANDIDATES: "No candidate yet in",
    ProposalSource.SHORTLIST: "No shortlisted name in",
}


def _terms(weighting: StockWeighting, names: Sequence[Name]) -> dict[str, Decimal]:
    """Each name's weighting term by ISIN. A name without a composite takes the mean of the
    others' exp(composite), which gives it exactly the sector's equal share before caps.
    """
    if weighting == StockWeighting.EQUAL:
        return {name.isin: Decimal(1) for name in names}
    with decimal.localcontext(prec=PRECISION):
        scored = {name.isin: name.composite.exp() for name in names if name.composite is not None}
        mean = sum(scored.values(), Decimal(0)) / len(scored) if scored else Decimal(1)
    return {name.isin: scored.get(name.isin, mean) for name in names}


def _sector(
    settings: ProposalSettings,
    source: ProposalSource,
    row: allocation.Row,
    names: Sequence[Name],
) -> tuple[SectorRow | None, list[Unallocated]]:
    code, sector_name, run_weight = row.sector_code, row.sector_name, row.weight
    if not names:
        return None, [
            Unallocated(
                Shortfall.NO_NAME,
                code,
                sector_name,
                run_weight,
                f"{_NO_NAME[source]} {sector_name}: {_percent(run_weight)} unallocated.",
            )
        ]
    parts = []
    budget = min(run_weight, Decimal(settings.sector_cap).quantize(_CENT))
    if budget < run_weight:
        parts.append(
            Unallocated(
                Shortfall.SECTOR_CAP,
                code,
                sector_name,
                run_weight - budget,
                f"{sector_name} is held at the {settings.sector_cap}% sector cap, below its "
                f"{_percent(run_weight)} in the run: {_percent(run_weight - budget)} "
                "unallocated.",
            )
        )
    cap = Decimal(settings.stock_cap)
    terms = _terms(settings.stock_weighting, names)
    exact = allocation.bounded(
        terms, dict.fromkeys(terms, Decimal(0)), dict.fromkeys(terms, cap), budget
    )
    placed = min(budget, (cap * len(names)).quantize(_CENT))
    if placed < budget:
        parts.append(
            Unallocated(
                Shortfall.STOCK_CAP,
                code,
                sector_name,
                budget - placed,
                f"Every name in {sector_name} is at the {settings.stock_cap}% stock cap, so "
                f"the sector places {_percent(placed)} of its {_percent(budget)}: "
                f"{_percent(budget - placed)} unallocated.",
            )
        )
    ordered = sorted(names, key=lambda name: (-exact[name.isin], name.label, name.isin))
    shown = allocation.largest_remainder([exact[name.isin] for name in ordered], placed)
    score = settings.stock_weighting == StockWeighting.SCORE
    stocks = []
    for name, weight in zip(ordered, shown, strict=True):
        notes = []
        if score and name.composite is None:
            notes.append(
                "No company score at the run's moment, so it takes the sector's equal share "
                "before caps."
            )
        if exact[name.isin] == cap:
            notes.append(f"Held at the {settings.stock_cap}% stock cap.")
        stocks.append(
            StockRow(
                name,
                terms[name.isin].quantize(_SHOWN) if score else None,
                weight,
                exact[name.isin] == cap,
                " ".join(notes) or None,
            )
        )
    return SectorRow(
        code, sector_name, run_weight, placed, budget < run_weight, tuple(stocks)
    ), parts


def _mix(
    target: MixTarget | None, sectors: Sequence[SectorRow], invested: Decimal
) -> tuple[MixRow, ...]:
    weights = dict.fromkeys(MIX_BUCKETS, Decimal("0.00"))
    for sector in sectors:
        for stock in sector.stocks:
            weights[stock.name.bucket] = (
                weights.get(stock.name.bucket, Decimal("0.00")) + stock.weight
            )
    buckets = [bucket for bucket in weights if bucket in MIX_BUCKETS or weights[bucket] > 0]
    shares: list[Decimal | None] = [None] * len(buckets)
    if invested > 0:
        with decimal.localcontext(prec=PRECISION):
            shares = list(
                allocation.largest_remainder(
                    [weights[bucket] * _HUNDRED / invested for bucket in buckets]
                )
            )
    rows = []
    for bucket, share in zip(buckets, shares, strict=True):
        wanted = None if target is None else target.of(bucket)
        gap = None if wanted is None or share is None else share - wanted
        rows.append(MixRow(bucket, weights[bucket], share, wanted, gap))
    return tuple(rows)


def propose(
    settings: ProposalSettings,
    source: ProposalSource,
    weights: Allocation,
    names: Sequence[Name],
    *,
    run: RunRef | None,
) -> Proposal:
    """The proposal for the chosen `names` under the run's sector `weights`."""
    held = [row for row in weights.rows if row.weight > 0]
    by_sector: dict[str, list[Name]] = {}
    for name in names:
        by_sector.setdefault(name.sector_code, []).append(name)
    shortfalls = []
    if weights.unallocated > 0:
        shortfalls.append(
            Unallocated(
                Shortfall.RUN,
                None,
                None,
                weights.unallocated,
                weights.detail
                or f"The run's sector weights leave {_percent(weights.unallocated)} unallocated.",
            )
        )
    sectors = []
    for row in held:
        sector, parts = _sector(settings, source, row, by_sector.get(row.sector_code, []))
        if sector is not None:
            sectors.append(sector)
        shortfalls.extend(parts)
    codes = {row.sector_code for row in held}
    why = {row.sector_code: row.no_candidate for row in weights.rows}
    outside = tuple(
        Outside(
            name,
            f"{name.sector_name} has no weight in this run"
            + (f" ({missing.detail})" if (missing := why.get(name.sector_code)) is not None else "")
            + f", so {name.label} gets none.",
        )
        for name in names
        if name.sector_code not in codes
    )
    unallocated = sum((part.weight for part in shortfalls), Decimal("0.00"))
    invested = sum((sector.weight for sector in sectors), Decimal("0.00"))
    return Proposal(
        run=run,
        source=source,
        settings=settings,
        allocation=weights.settings,
        sectors=tuple(sectors),
        invested=invested,
        unallocated=unallocated,
        shortfalls=tuple(shortfalls),
        outside=outside,
        mix=_mix(settings.mix_target, sectors, invested),
        detail=weights.detail if not held else None,
    )


def _candidate_names(session: Session, at: datetime, held: set[str]) -> list[Name]:
    found = session.execute(
        select(Instrument, Sector.code, Sector.name)
        .join(Candidate, Candidate.instrument_id == Instrument.id)
        .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
        .join(Sector, Sector.code == InstrumentSector.sector_code)
        .where(Candidate.state.in_(CHOSEN_STATES))
        .order_by(Sector.sort_order, Instrument.symbol, Instrument.id)
    ).all()
    composites: dict[int, Decimal | None] = {}
    for code in sorted({code for _, code, _ in found} & held):
        for company in scores.sector_companies(session, code, at).companies:
            composites[company.instrument_id] = company.composite
    classes = caps.cap_classes(
        session, at=at, isins=[instrument.isin for instrument, _, _ in found]
    )
    return [
        Name(
            instrument.id,
            instrument.isin,
            instrument.symbol,
            instrument.name,
            code,
            sector_name,
            composites.get(instrument.id),
            funnel.bucket_of(classes.state(instrument.isin)),
        )
        for instrument, code, sector_name in found
    ]


def _shortlist_names(screen: funnel.Screen) -> list[Name]:
    return [
        Name(
            name.instrument_id,
            name.isin,
            name.symbol,
            name.name,
            name.sector_code,
            name.sector_name,
            None if name.company is None else name.company.composite,
            name.bucket,
        )
        for name in screen.names
        if name.dropped_at is None
    ]


def proposal(session: Session, run_id: int | None, source: ProposalSource) -> Proposal:
    """The proposal for a research run (the newest unless one is given) under the allocation
    and proposal settings in force now. Raises `RunNotFoundError` for a run that does not exist.
    """
    settings = proposal_settings(session)
    chosen = newest_run_id(session) if run_id is None else run_id
    if chosen is None:
        return Proposal(
            run=None,
            source=source,
            settings=settings,
            allocation=allocation.allocation_settings(session),
            sectors=(),
            invested=Decimal("0.00"),
            unallocated=Decimal("100.00"),
            shortfalls=(),
            outside=(),
            mix=(),
            detail="No research run yet. Take one on the Sectors screen.",
        )
    run = session.get(ResearchRun, chosen)
    if run is None:
        raise RunNotFoundError(f"no research run {chosen}")
    screen = funnel.screen_run(session, run.id)
    weights = screen.weights
    if source == ProposalSource.SHORTLIST:
        names = _shortlist_names(screen)
    else:
        held = {row.sector_code for row in weights.rows if row.weight > 0}
        names = _candidate_names(session, run.taken_at, held)
    return propose(settings, source, weights, names, run=RunRef(run.id, run.taken_at))
