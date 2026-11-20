"""The candidate board and one company's page on it, computed when read.

A shortlisted company without a stored candidate is screened. The shortlist is the universe
screen's for a research run (the newest unless one is given), under the settings in force when
read, so a screened name can come and go with the settings while a stored candidate stays.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.candidates.decisions import ThesisText, newest_run_id
from alphapulse.companies import scores
from alphapulse.models import (
    Candidate,
    Instrument,
    InstrumentSector,
    ResearchRun,
    Sector,
    SectorScore,
    Thesis,
)
from alphapulse.models.enums import CandidateState, SectorStage
from alphapulse.screen import funnel
from alphapulse.screen.funnel import ScreenStep


class BoardState(StrEnum):
    SCREENED = "screened"
    RESEARCHING = CandidateState.RESEARCHING.value
    CANDIDATE = CandidateState.CANDIDATE.value
    WATCHLIST = CandidateState.WATCHLIST.value
    REJECTED = CandidateState.REJECTED.value


class NotInUniverseError(LookupError):
    pass


@dataclass(frozen=True)
class RunRef:
    id: int
    taken_at: datetime


@dataclass(frozen=True)
class Company:
    instrument_id: int
    isin: str
    symbol: str | None
    name: str
    sector_code: str
    sector_name: str


@dataclass(frozen=True)
class BoardRow:
    company: Company
    state: BoardState
    # On the shortlist of the board's run.
    on_shortlist: bool
    # The stored candidate, None for a screened name.
    candidate: Candidate | None


@dataclass(frozen=True)
class Board:
    # None when no research run has been taken.
    run: RunRef | None
    # Screened names in the screen's order, then stored candidates, newest change first.
    rows: tuple[BoardRow, ...]


def _shortlist(session: Session, run_id: int | None) -> tuple[RunRef | None, list[Company]]:
    if run_id is None:
        return None, []
    found = funnel.screen_run(session, run_id)
    return RunRef(found.run_id, found.taken_at), [
        Company(
            name.instrument_id,
            name.isin,
            name.symbol,
            name.name,
            name.sector_code,
            name.sector_name,
        )
        for name in found.names
        if name.dropped_at is None
    ]


def board(session: Session, run_id: int | None) -> Board:
    """Raises `RunNotFoundError` for a run that does not exist."""
    run, shortlist = _shortlist(session, newest_run_id(session) if run_id is None else run_id)
    on_shortlist = {company.instrument_id for company in shortlist}
    stored = [
        BoardRow(
            Company(instrument.id, instrument.isin, instrument.symbol, instrument.name, code, name),
            BoardState(candidate.state.value),
            instrument.id in on_shortlist,
            candidate,
        )
        for candidate, instrument, code, name in session.execute(
            select(Candidate, Instrument, Sector.code, Sector.name)
            .join(Instrument, Instrument.id == Candidate.instrument_id)
            .join(InstrumentSector, InstrumentSector.instrument_id == Instrument.id)
            .join(Sector, Sector.code == InstrumentSector.sector_code)
            .order_by(Candidate.changed_at.desc(), Instrument.symbol, Instrument.id)
        )
    ]
    started = {row.company.instrument_id for row in stored}
    screened = [
        BoardRow(company, BoardState.SCREENED, True, None)
        for company in shortlist
        if company.instrument_id not in started
    ]
    return Board(run, (*screened, *stored))


@dataclass(frozen=True)
class SectorReading:
    """The company's sector in one research run."""

    run: RunRef
    composite: Decimal | None
    stage: SectorStage | None
    # Why there is no stage.
    stage_detail: str | None
    early: bool


@dataclass(frozen=True)
class CompanyScoreNow:
    """The company's score against its sector's current Nifty 500 members (funnel L4)."""

    at: datetime
    member: bool
    composite: Decimal | None
    partial: bool
    # 1 the highest composite in the sector. None without a composite.
    rank: int | None
    ranked: int


@dataclass(frozen=True)
class ScreenNow:
    """Where the company stands in the newest run's screen, under the settings in force."""

    run: RunRef
    # None when it is on the shortlist.
    dropped_at: ScreenStep | None
    reason: str | None


@dataclass(frozen=True)
class Detail:
    company: Company
    # None when it is neither stored nor on the newest shortlist.
    state: BoardState | None
    candidate: Candidate | None
    thesis: ThesisText | None
    thesis_updated_at: datetime | None
    newest: SectorReading | None
    started: SectorReading | None
    score: CompanyScoreNow
    screen: ScreenNow | None


def _sector_reading(session: Session, run_id: int | None, sector_code: str) -> SectorReading | None:
    if run_id is None:
        return None
    found = session.execute(
        select(ResearchRun.taken_at, SectorScore)
        .join(SectorScore, SectorScore.run_id == ResearchRun.id)
        .where(ResearchRun.id == run_id, SectorScore.sector_code == sector_code)
    ).one_or_none()
    if found is None:
        return None
    taken_at, score = found
    return SectorReading(
        RunRef(run_id, taken_at), score.composite, score.stage, score.stage_detail, score.early
    )


def _screen_now(session: Session, run_id: int | None, instrument_id: int) -> ScreenNow | None:
    if run_id is None:
        return None
    found = funnel.screen_run(session, run_id)
    run = RunRef(found.run_id, found.taken_at)
    for name in found.names:
        if name.instrument_id == instrument_id:
            return ScreenNow(run, name.dropped_at, name.reason)
    return ScreenNow(run, ScreenStep.NIFTY_500, f"Not a Nifty 500 member on {found.day:%d %b %Y}.")


def _score_now(
    session: Session, sector_code: str, instrument_id: int, now: datetime
) -> CompanyScoreNow:
    sector = scores.sector_companies(session, sector_code, now)
    ranked = sum(company.composite is not None for company in sector.companies)
    for company in sector.companies:
        if company.instrument_id == instrument_id:
            return CompanyScoreNow(
                now, True, company.composite, company.partial, company.rank, ranked
            )
    return CompanyScoreNow(now, False, None, False, None, ranked)


def detail(session: Session, instrument: Instrument, *, now: datetime) -> Detail:
    found = session.execute(
        select(Sector.code, Sector.name)
        .join(InstrumentSector, InstrumentSector.sector_code == Sector.code)
        .where(InstrumentSector.instrument_id == instrument.id)
    ).one_or_none()
    if found is None:
        raise NotInUniverseError(
            f"{instrument.symbol or instrument.name} is not in the Nifty 500 list."
        )
    company = Company(
        instrument.id, instrument.isin, instrument.symbol, instrument.name, found[0], found[1]
    )
    candidate = session.get(Candidate, instrument.id)
    thesis = session.get(Thesis, instrument.id)
    newest = newest_run_id(session)
    screen = _screen_now(session, newest, instrument.id)
    if candidate is not None:
        state: BoardState | None = BoardState(candidate.state.value)
    elif screen is not None and screen.dropped_at is None:
        state = BoardState.SCREENED
    else:
        state = None
    return Detail(
        company=company,
        state=state,
        candidate=candidate,
        thesis=None if thesis is None else ThesisText.stored(thesis),
        thesis_updated_at=None if thesis is None else thesis.updated_at,
        newest=_sector_reading(session, newest, company.sector_code),
        started=None
        if candidate is None
        else _sector_reading(session, candidate.run_id, company.sector_code),
        score=_score_now(session, company.sector_code, instrument.id, now),
        screen=screen,
    )
