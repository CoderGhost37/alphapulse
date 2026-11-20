"""What Research → Journal reads: every decision on a name with its price 3, 6 and 12 months
later, and every stored research run judged over the 3 and 6 months after it. Both are
computed when read.
"""

from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, Field

from alphapulse.candidates import journal
from alphapulse.candidates.journal import Decision, JournalBucket, ThesisSource
from alphapulse.models.enums import Factor
from alphapulse.scoring import forward
from alphapulse.scoring.factors import BY_FACTOR
from alphapulse.scoring.sector_index import Close
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now
from alphapulse.universe.sectors import SECTORS

router = APIRouter(prefix="/api/journal", tags=["journal"])
_SECTOR_NAMES = {sector.code: sector.name for sector in SECTORS}


class JournalCloseOut(BaseModel):
    day: date = Field(description="The session the close is from.")
    close: Exact = Field(description="Rupees, adjusted for splits and bonuses.")


class ThesisAtOut(BaseModel):
    why_company: str | None
    why_now: str | None
    must_go_right: str | None
    proves_wrong: str | None
    exit_triggers: str | None


class JournalRunOut(BaseModel):
    id: int
    taken_at: IstDatetime


class JournalHorizonOut(BaseModel):
    months: int
    day: date = Field(description="The day the horizon ends. Due until it has passed.")
    matured: bool
    end: JournalCloseOut | None = Field(description="The name's close at the horizon.")
    name_return: Exact | None = Field(description="Percent, 4 places.")
    nifty_return: Exact | None
    sector_return: Exact | None = Field(description="The name's sector's own index, percent.")
    over_nifty: Exact | None = Field(description="Name less Nifty 500, percentage points.")
    over_sector: Exact | None = Field(description="Name less its sector, percentage points.")
    notes: list[str] = Field(description="Why a value is missing.")


class EntryOut(BaseModel):
    id: int = Field(description="The audit row the entry is read from.")
    isin: str
    symbol: str | None
    name: str
    sector_code: str | None
    sector_name: str | None
    decided_at: IstDatetime
    day: date = Field(description="The IST day of the decision. Returns start at its close.")
    decision: Decision
    bucket: JournalBucket | None = Field(
        description="Its summary group. Null for a Start research the name has moved on from."
    )
    thesis: ThesisAtOut | None = Field(description="Null when none was written by then.")
    thesis_source: ThesisSource
    reject_reason: str | None
    run: JournalRunOut | None = Field(description="The run research started from.")
    start: JournalCloseOut | None = Field(description="The name's close on the entry day.")
    sector_basis: str | None = Field(
        description="Set when the sector index cannot use the members of the entry day."
    )
    horizons: list[JournalHorizonOut]


class JournalSummaryOut(BaseModel):
    bucket: JournalBucket
    months: int
    matured: int = Field(description="Entries whose horizon has passed.")
    measured: int = Field(description="Matured with a close at both ends for it and the index.")
    beat: int = Field(description="Measured entries that beat the Nifty 500.")
    beat_share: Exact | None = Field(description="Percent of measured, 2 places.")
    mean_over_nifty: Exact | None = Field(description="Percentage points, 4 places.")
    median_over_nifty: Exact | None
    warning: bool = Field(description="Fewer matured entries than `min_matured`.")


class JournalOut(BaseModel):
    horizons: list[int]
    min_matured: int
    summary: list[JournalSummaryOut]
    entries: list[EntryOut] = Field(description="Newest first.")


class WeighedFactorOut(BaseModel):
    factor: Factor
    name: str
    weight: Exact
    scored: bool = Field(description="False when the factor had no Z in the run.")


class SectorReturnOut(BaseModel):
    code: str
    name: str
    composite: Exact
    sector_return: Exact | None = Field(description="Percent over the window.")


class RunWindowOut(BaseModel):
    months: int
    day: date = Field(description="The day the window ends. Due until it has passed.")
    matured: bool
    sectors: int | None = Field(description="Sectors with a composite and a return.")
    third: int | None = Field(description="Sectors in each third; 0 when not tested.")
    top: list[SectorReturnOut]
    bottom: list[SectorReturnOut]
    top_return: Exact | None
    bottom_return: Exact | None
    spread: Exact | None = Field(description="Top less bottom, percentage points.")
    nifty_return: Exact | None
    top_less_nifty: Exact | None


class RunOutcomeOut(BaseModel):
    id: int
    taken_at: IstDatetime
    day: date
    factors: list[WeighedFactorOut] = Field(description="Built factors weighted above 0.")
    sectors_with_composite: int
    windows: list[RunWindowOut]


class RunStatsOut(BaseModel):
    runs: int = Field(description="Matured runs tested: a composite and a return for 5 sectors.")
    hits: int
    hit_rate: Exact | None
    mean_spread: Exact | None
    median_spread: Exact | None
    mean_top_less_nifty: Exact | None


class RunSummaryOut(BaseModel):
    months: int
    matured: int = Field(description="Runs whose window has passed.")
    stats: RunStatsOut | None = Field(description="Null with fewer than `min_runs` matured.")


class RunsForwardOut(BaseModel):
    min_runs: int
    thirds: str
    first_due: date | None = Field(
        description="When no run has matured: the day the first 3-month window ends."
    )
    summary: list[RunSummaryOut]
    runs: list[RunOutcomeOut] = Field(description="Newest first.")


def _close(found: Close | None) -> JournalCloseOut | None:
    return None if found is None else JournalCloseOut(day=found.day, close=found.close)


def _entry(entry: journal.Entry) -> EntryOut:
    company = entry.company
    return EntryOut(
        id=entry.audit_id,
        isin=company.isin,
        symbol=company.symbol,
        name=company.name,
        sector_code=company.sector_code,
        sector_name=company.sector_name,
        decided_at=entry.decided_at,
        day=entry.day,
        decision=entry.decision,
        bucket=entry.bucket,
        thesis=None if entry.thesis is None else ThesisAtOut(**entry.thesis.as_json()),
        thesis_source=entry.thesis_source,
        reject_reason=entry.reject_reason,
        run=None
        if entry.run_id is None or entry.run_taken_at is None
        else JournalRunOut(id=entry.run_id, taken_at=entry.run_taken_at),
        start=_close(entry.start),
        sector_basis=entry.sector_basis,
        horizons=[
            JournalHorizonOut(
                months=h.months,
                day=h.day,
                matured=h.matured,
                end=_close(h.end),
                name_return=h.name_return,
                nifty_return=h.nifty_return,
                sector_return=h.sector_return,
                over_nifty=h.over_nifty,
                over_sector=h.over_sector,
                notes=list(h.notes),
            )
            for h in entry.horizons
        ],
    )


@router.get("")
def get_journal(db: Db, now: Now) -> JournalOut:
    """Every Start research and every move into candidate, watchlist or rejected, newest
    first, with the thesis as it stood and the returns that have matured, and for each group
    and horizon how the matured entries did against the Nifty 500.
    """
    found = journal.journal(db, now=now)
    return JournalOut(
        horizons=list(journal.HORIZONS),
        min_matured=journal.MIN_MATURED,
        summary=[
            JournalSummaryOut(
                bucket=row.bucket,
                months=row.months,
                matured=row.matured,
                measured=row.measured,
                beat=row.beat,
                beat_share=row.beat_share,
                mean_over_nifty=row.mean_over_nifty,
                median_over_nifty=row.median_over_nifty,
                warning=row.warning,
            )
            for row in found.summary
        ],
        entries=[_entry(entry) for entry in found.entries],
    )


def _sectors(
    codes: tuple[str, ...], outcome: forward.RunOutcome, horizon: forward.RunHorizon
) -> list[SectorReturnOut]:
    return [
        SectorReturnOut(
            code=code,
            name=_SECTOR_NAMES[code],
            composite=outcome.composites[code],
            sector_return=horizon.returns.get(code),
        )
        for code in codes
    ]


def _window(outcome: forward.RunOutcome, horizon: forward.RunHorizon) -> RunWindowOut:
    found = horizon.window
    if found is None:
        return RunWindowOut(
            months=horizon.months,
            day=horizon.day,
            matured=False,
            sectors=None,
            third=None,
            top=[],
            bottom=[],
            top_return=None,
            bottom_return=None,
            spread=None,
            nifty_return=None,
            top_less_nifty=None,
        )
    return RunWindowOut(
        months=horizon.months,
        day=horizon.day,
        matured=True,
        sectors=found.sectors,
        third=found.third,
        top=_sectors(found.top, outcome, horizon),
        bottom=_sectors(found.bottom, outcome, horizon),
        top_return=found.top_return,
        bottom_return=found.bottom_return,
        spread=found.spread,
        nifty_return=found.nifty_return,
        top_less_nifty=found.top_less_nifty,
    )


@router.get("/runs")
def get_runs_forward(db: Db, now: Now) -> RunsForwardOut:
    """Every stored research run, newest first, judged over the 3 and 6 months after it: its
    top third of sectors by composite against its bottom third, by the backtest's rule. The
    summary needs 12 matured runs.
    """
    found = forward.runs_forward(db, now=now)
    return RunsForwardOut(
        min_runs=forward.MIN_RUNS,
        thirds=forward.THIRDS,
        first_due=found.first_due,
        summary=[
            RunSummaryOut(
                months=row.months,
                matured=row.matured,
                stats=None
                if row.stats is None
                else RunStatsOut(
                    runs=row.stats.months,
                    hits=row.stats.hits,
                    hit_rate=row.stats.hit_rate,
                    mean_spread=row.stats.mean_spread,
                    median_spread=row.stats.median_spread,
                    mean_top_less_nifty=row.stats.mean_top_less_nifty,
                ),
            )
            for row in found.summary
        ],
        runs=[
            RunOutcomeOut(
                id=outcome.run_id,
                taken_at=outcome.taken_at,
                day=outcome.day,
                factors=[
                    WeighedFactorOut(
                        factor=factor.factor,
                        name=BY_FACTOR[factor.factor].name,
                        weight=factor.weight,
                        scored=factor.scored,
                    )
                    for factor in outcome.factors
                ],
                sectors_with_composite=len(outcome.composites),
                windows=[_window(outcome, horizon) for horizon in outcome.horizons],
            )
            for outcome in found.runs
        ],
    )
