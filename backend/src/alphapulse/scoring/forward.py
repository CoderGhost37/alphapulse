"""Judging the stored research runs going forward. Every run at least 3 months old ranks its
sectors by its own stored composites, and each sector's own index return over the next 3 and 6
months says whether the top third beat the bottom third, by the backtest's thirds rule. Unlike
the backtest this judges the live model as it was, factors 1 and 2 (themes and activity)
included. Computed when read, never stored.

A run's sector indexes use the Nifty 500 members and the AMFI list in use at the run's moment,
as the run itself read them.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import ResearchRun, ResearchRunFactor, SectorScore
from alphapulse.models.enums import Factor, FactorRunStatus
from alphapulse.scoring import activity, backtest, sector_index
from alphapulse.scoring.backtest import Stats, Window
from alphapulse.scoring.sector_index import Basket, Close
from alphapulse.universe.caps import selected
from alphapulse.universe.sectors import SECTORS

HORIZONS = backtest.HORIZONS
THIRDS = backtest.THIRDS
# Fewer matured runs than this show only their count and a warning: a handful of months,
# overlapping when runs are close together, says nothing about the model.
MIN_RUNS = 12


class Baskets:
    """Nifty 500 baskets read once per IST day and AMFI list in use."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._found: dict[tuple[date, int | None], Basket] = {}

    def at(self, moment: datetime) -> Basket:
        in_use = selected(self._session, at=moment)
        key = (moment.astimezone(IST).date(), None if in_use is None else in_use.id)
        if key not in self._found:
            self._found[key] = sector_index.basket(self._session, at=moment)
        return self._found[key]


def closes(
    session: Session, instrument_ids: Collection[int], days: Collection[date]
) -> tuple[dict[date, dict[int, Close]], dict[date, Close | None]]:
    """Each instrument's close and the Nifty 500's close for each day, by the 7-day rule."""
    unique = set(days)
    return (
        sector_index.member_closes(session, set(instrument_ids), unique),
        {day: sector_index.index_close(session, day) for day in unique},
    )


def percent(value: Decimal | None) -> Decimal | None:
    return None if value is None else activity.rounded(value)


def matured(day: date, today: date) -> bool:
    """A horizon's day has a final close once it has passed."""
    return day < today


@dataclass(frozen=True)
class WeighedFactor:
    factor: Factor
    weight: Decimal
    scored: bool


@dataclass(frozen=True)
class RunHorizon:
    months: int
    # The day the window ends: the same day `months` later, or that month's last day.
    day: date
    # None while the day has not passed.
    window: Window | None
    # Each sector's return over the window, percent, 4 places, for the sectors in a third.
    returns: Mapping[str, Decimal]


@dataclass(frozen=True)
class RunOutcome:
    run_id: int
    taken_at: datetime
    day: date
    factors: tuple[WeighedFactor, ...]
    composites: Mapping[str, Decimal]
    horizons: tuple[RunHorizon, ...]


@dataclass(frozen=True)
class HorizonSummary:
    months: int
    matured: int
    # None with fewer than `MIN_RUNS` matured runs.
    stats: Stats | None


@dataclass(frozen=True)
class RunsForward:
    runs: tuple[RunOutcome, ...]
    summary: tuple[HorizonSummary, ...]
    # The first day a run's 3-month window ends, when none has matured. None with no run or
    # once one has.
    first_due: date | None


def _weighed(session: Session, run_ids: Sequence[int]) -> dict[int, list[WeighedFactor]]:
    found: dict[int, list[WeighedFactor]] = {run_id: [] for run_id in run_ids}
    rows = session.scalars(
        select(ResearchRunFactor).where(
            ResearchRunFactor.run_id.in_(run_ids),
            ResearchRunFactor.status != FactorRunStatus.NOT_BUILT,
            ResearchRunFactor.weight > 0,
        )
    )
    order = list(Factor)
    for row in sorted(rows, key=lambda row: order.index(row.factor)):
        found[row.run_id].append(
            WeighedFactor(row.factor, row.weight, row.status == FactorRunStatus.SCORED)
        )
    return found


def _composites(session: Session, run_ids: Sequence[int]) -> dict[int, dict[str, Decimal]]:
    found: dict[int, dict[str, Decimal]] = {run_id: {} for run_id in run_ids}
    rows = session.execute(
        select(SectorScore.run_id, SectorScore.sector_code, SectorScore.composite).where(
            SectorScore.run_id.in_(run_ids), SectorScore.composite.is_not(None)
        )
    ).all()
    for run_id, code, composite in rows:
        if composite is not None:
            found[run_id][code] = composite
    return found


def runs_forward(session: Session, *, now: datetime) -> RunsForward:
    """Every stored run, newest first, with its windows that have passed by `now`."""
    today = now.astimezone(IST).date()
    stored = session.scalars(
        select(ResearchRun).order_by(ResearchRun.taken_at.desc(), ResearchRun.id.desc())
    ).all()
    run_ids = [run.id for run in stored]
    weighed = _weighed(session, run_ids)
    composites = _composites(session, run_ids)
    baskets = Baskets(session)
    days = {run.id: run.taken_at.astimezone(IST).date() for run in stored}
    ends = {
        run.id: {h: sector_index.months_after(days[run.id], h) for h in HORIZONS} for run in stored
    }
    ripe = [run for run in stored if matured(ends[run.id][HORIZONS[0]], today)]
    members = {run.id: baskets.at(run.taken_at) for run in ripe}
    wanted = {
        member.instrument_id
        for basket in members.values()
        for member in basket.members
        if member.units is not None
    }
    asked = {days[run.id] for run in ripe} | {
        end for run in ripe for end in ends[run.id].values() if matured(end, today)
    }
    member_closes, nifty = closes(session, wanted, asked)

    outcomes = []
    for run in stored:
        start = days[run.id]
        ranked = backtest.rank_by_composite(composites[run.id])
        horizons = []
        for months in HORIZONS:
            end = ends[run.id][months]
            if not matured(end, today):
                horizons.append(RunHorizon(months, end, None, {}))
                continue
            basket = members[run.id]
            returns = {}
            for sector in SECTORS:
                found = sector_index.sector_return(
                    basket.in_sector(sector.code), member_closes[start], member_closes[end]
                )
                returns[sector.code] = None if found is None else percent(found.percent)
            found_window = backtest.window(
                months,
                end,
                ranked,
                returns,
                percent(sector_index.index_return(nifty[start], nifty[end])),
            )
            horizons.append(
                RunHorizon(
                    months,
                    end,
                    found_window,
                    {
                        code: value
                        for code in (*found_window.top, *found_window.bottom)
                        if (value := returns[code]) is not None
                    },
                )
            )
        outcomes.append(
            RunOutcome(
                run.id,
                run.taken_at,
                start,
                tuple(weighed[run.id]),
                composites[run.id],
                tuple(horizons),
            )
        )

    summary = []
    for index, months in enumerate(HORIZONS):
        windows = [
            window for outcome in outcomes if (window := outcome.horizons[index].window) is not None
        ]
        summary.append(
            HorizonSummary(
                months, len(windows), backtest.stats(windows) if len(windows) >= MIN_RUNS else None
            )
        )
    first_due = None
    if stored and not ripe:
        first_due = min(ends[run.id][HORIZONS[0]] for run in stored)
    return RunsForward(tuple(outcomes), tuple(summary), first_due)
