"""Each sector's stage: whether its move against the Nifty 500 has started.

Week ends are Fridays: the latest Friday on or before the run's IST date, and each Friday before
it. A sector's weekly return is its own index's (`sector_index.sector_growth`, today's members
with units and a close at both Fridays), and the Nifty 500's is from its closes by the same
7-day rule. RS is the sector's chained level over the Nifty 500's, both starting at 1 on the
oldest Friday used. The series runs back from the newest Friday and stops at the first week
either side has no return.

RS trend is RS over its mean across the 26 weeks ending that week, rounded to 4 places.
Momentum is the rounded trend now less the rounded trend 4 weeks before, and weeks above counts
the weeks ending now whose rounded trend is above 1, at most 52. The stage follows from those
three by `classify`, so a stored row explains its stage by itself.
"""

import decimal
import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models.enums import Factor, SectorStage
from alphapulse.scoring import activity, sector_index
from alphapulse.universe.sectors import SECTORS

TREND_WEEKS = 26
MOMENTUM_WEEKS = 4
JUST_STARTED_WEEKS = 8
MAX_WEEKS_ABOVE = 52
# A trend now and one 4 weeks before.
NEEDED_WEEKS = TREND_WEEKS + MOMENTUM_WEEKS
# Enough Fridays for a trend in each week `weeks_above` can count.
FRIDAYS = MAX_WEEKS_ABOVE + TREND_WEEKS - 1
_FRIDAY = 4

# A stage that is turning is early when real activity or earnings back it: one of these has a Z
# above 0 in the same run. A factor not built yet has no Z, so it joins once it is built.
FUNDAMENTAL_FACTORS = (Factor.ACTIVITY_ACCELERATION, Factor.EARNINGS_MOMENTUM)
EARLY_STAGES = frozenset({SectorStage.STARTING, SectorStage.JUST_STARTED})

# The plan's table, by (RS trend above 1, RS momentum above 0). A trend of exactly 1 is not
# above and a momentum of exactly 0 is not rising.
_TABLE: Mapping[tuple[bool, bool], SectorStage] = {
    (False, True): SectorStage.STARTING,
    (True, True): SectorStage.JUST_STARTED,
    (True, False): SectorStage.FADING,
    (False, False): SectorStage.NOT_STARTED,
}


@dataclass(frozen=True)
class Rs:
    # 4 places.
    trend: Decimal
    trend_before: Decimal
    weeks_above: int

    @property
    def momentum(self) -> Decimal:
        return self.trend - self.trend_before


@dataclass(frozen=True)
class StageReading:
    # The newest Friday asked.
    week: date
    # The readings, or why there are none.
    rs: Rs | str

    @property
    def stage(self) -> SectorStage | None:
        return classify(self.rs) if isinstance(self.rs, Rs) else None

    @property
    def detail(self) -> str | None:
        return self.rs if isinstance(self.rs, str) else None


def classify(rs: Rs) -> SectorStage:
    stage = _TABLE[rs.trend > 1, rs.momentum > 0]
    if stage == SectorStage.JUST_STARTED and rs.weeks_above > JUST_STARTED_WEEKS:
        return SectorStage.UNDERWAY
    return stage


def is_early(stage: SectorStage | None, zs: Mapping[Factor, Decimal]) -> bool:
    return stage in EARLY_STAGES and any(zs.get(factor, 0) > 0 for factor in FUNDAMENTAL_FACTORS)


def fridays(as_of: datetime) -> list[date]:
    """The Fridays read, newest first."""
    today = as_of.astimezone(IST).date()
    newest = today - timedelta(days=(today.weekday() - _FRIDAY) % 7)
    return [newest - timedelta(weeks=n) for n in range(FRIDAYS)]


def _rs(relatives: Sequence[Decimal]) -> Rs:
    """`relatives` are each week's sector growth over the Nifty 500's, newest first."""
    with decimal.localcontext(prec=sector_index.PRECISION):
        levels = [Decimal(1)]
        for relative in reversed(relatives):
            levels.append(levels[-1] * relative)
        levels.reverse()
        trends = [
            activity.rounded(levels[n] * TREND_WEEKS / sum(levels[n : n + TREND_WEEKS]))
            for n in range(len(levels) - TREND_WEEKS + 1)
        ]
    weeks_above = 0
    while weeks_above < min(len(trends), MAX_WEEKS_ABOVE) and trends[weeks_above] > 1:
        weeks_above += 1
    return Rs(trends[0], trends[MOMENTUM_WEEKS], weeks_above)


def read(session: Session, as_of: datetime) -> dict[str, StageReading]:
    """Every sector's stage at the newest Friday on or before `as_of`'s IST date."""
    days = fridays(as_of)
    newest = days[0]
    basket = sector_index.basket(session, at=as_of)
    weighted = [member.instrument_id for member in basket.members if member.units is not None]
    closes = sector_index.member_closes(session, weighted, days)
    benchmark = [sector_index.index_close(session, day) for day in days]
    benchmark_growth: list[Decimal | None] = []
    with decimal.localcontext(prec=sector_index.PRECISION):
        for later, earlier in itertools.pairwise(benchmark):
            benchmark_growth.append(
                None if later is None or earlier is None else later.close / earlier.close
            )

    readings = {}
    for sector in SECTORS:
        members = basket.in_sector(sector.code)
        if basket.cap_list is None:
            readings[sector.code] = StageReading(
                newest, "No AMFI market-cap list was in use, so no member has a weight."
            )
            continue
        if not members:
            readings[sector.code] = StageReading(newest, "No Nifty 500 member is in this sector.")
            continue
        relatives: list[Decimal] = []
        stop = None
        for n, against in enumerate(benchmark_growth):
            end, start = days[n], days[n + 1]
            if against is None:
                missing = start if benchmark[n] is not None else end
                stop = (
                    f"The Nifty 500 has no close within {sector_index.STALE_DAYS} days up to "
                    f"{missing:%d %b %Y}."
                )
                break
            found = sector_index.sector_growth(members, closes[start], closes[end])
            if found is None:
                stop = (
                    f"No member had a weight and a close within {sector_index.STALE_DAYS} days "
                    f"up to both {start:%d %b %Y} and {end:%d %b %Y}."
                )
                break
            with decimal.localcontext(prec=sector_index.PRECISION):
                relatives.append(found.ratio / against)
        values = len(relatives) + 1 if relatives else 0
        if values < NEEDED_WEEKS:
            readings[sector.code] = StageReading(
                newest,
                f"Only {values} weekly RS values end on {newest:%d %b %Y}, and a stage needs "
                f"{NEEDED_WEEKS}. {stop}",
            )
            continue
        readings[sector.code] = StageReading(newest, _rs(relatives))
    return readings
