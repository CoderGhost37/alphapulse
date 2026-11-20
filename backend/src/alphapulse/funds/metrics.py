"""The `fund_metrics` job: each live scheme's rolling returns, stored in `fund_metric_snapshot`.

Only schemes whose NAVs changed are worked again: a scheme's NAV count, sum and latest date
are compared with what its snapshot read. A scheme whose NAV stopped (no NAV in the 30 days
before the newest stored NAV, as the NAV job counts dormant schemes) is skipped and its
snapshot removed. The category medians are then taken again for every category a changed
scheme sits in, from the stored window returns.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import batched
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, insert, select
from sqlalchemy.orm import Session

from alphapulse.amfi.checks import DORMANT_AFTER
from alphapulse.funds.categories import peer_category, raw_categories
from alphapulse.funds.rolling import (
    HORIZONS,
    LOOKBACK_YEARS,
    MAX_GAP,
    MIN_PEERS,
    Navs,
    distribution,
    median,
    pays_out,
    rolling_windows,
    window,
    years_before,
)
from alphapulse.jobs.job import JobContext
from alphapulse.models import FundMetricSnapshot, NavSnapshot, Scheme
from alphapulse.models.enums import SchemePlan

_BATCH = 200
type Group = tuple[str, SchemePlan | None]


@dataclass(frozen=True)
class Fingerprint:
    as_of: date
    navs: int
    nav_sum: Decimal


def fingerprints(session: Session) -> dict[int, Fingerprint]:
    rows = session.execute(
        select(
            NavSnapshot.scheme_id,
            func.max(NavSnapshot.nav_date),
            func.count(),
            func.sum(NavSnapshot.nav),
        ).group_by(NavSnapshot.scheme_id)
    )
    return {scheme_id: Fingerprint(day, count, total) for scheme_id, day, count, total in rows}


def stopped_before(newest: date) -> date:
    """A scheme whose latest NAV is before this has stopped."""
    return newest - DORMANT_AFTER


def _stored(session: Session) -> dict[int, Fingerprint]:
    rows = session.execute(
        select(
            FundMetricSnapshot.scheme_id,
            FundMetricSnapshot.as_of,
            FundMetricSnapshot.navs,
            FundMetricSnapshot.nav_sum,
        ).distinct()
    )
    return {scheme_id: Fingerprint(day, count, total) for scheme_id, day, count, total in rows}


def load_navs(session: Session, scheme_ids: Sequence[int], since: date) -> dict[int, Navs]:
    days: dict[int, list[date]] = defaultdict(list)
    values: dict[int, list[Decimal]] = defaultdict(list)
    rows = session.execute(
        select(NavSnapshot.scheme_id, NavSnapshot.nav_date, NavSnapshot.nav)
        .where(NavSnapshot.scheme_id.in_(scheme_ids), NavSnapshot.nav_date >= since)
        .order_by(NavSnapshot.scheme_id, NavSnapshot.nav_date)
    )
    for scheme_id, day, nav in rows:
        days[scheme_id].append(day)
        values[scheme_id].append(nav)
    return {scheme_id: Navs(days[scheme_id], values[scheme_id]) for scheme_id in days}


def earliest_needed(as_of: date) -> date:
    """The oldest NAV any window as of `as_of` can read."""
    return years_before(as_of, LOOKBACK_YEARS + max(HORIZONS)) - MAX_GAP - timedelta(days=1)


def snapshot_rows(
    scheme_id: int, navs: Navs, print_: Fingerprint, now: datetime
) -> list[dict[str, Any]]:
    """One row per horizon, before the category medians are known."""
    rows = []
    for years in HORIZONS:
        windows = rolling_windows(navs, print_.as_of, years)
        spread = distribution([w.cagr for w in windows])
        point = window(navs, print_.as_of, years)
        rows.append(
            {
                "scheme_id": scheme_id,
                "horizon_years": years,
                "as_of": print_.as_of,
                "computed_at": now,
                "navs": print_.navs,
                "nav_sum": print_.nav_sum,
                "window_count": len(windows),
                "median": spread.median if spread else None,
                "p10": spread.p10 if spread else None,
                "p90": spread.p90 if spread else None,
                "benchmarked": 0,
                "beats": 0,
                "point_start": point.start if point else None,
                "point_return": point.cagr if point else None,
                "windows": [
                    {
                        "month_end": w.end_for.isoformat(),
                        "start": w.start.isoformat(),
                        "end": w.end.isoformat(),
                        "cagr": str(w.cagr),
                        "median": None,
                    }
                    for w in windows
                ],
            }
        )
    return rows


def _groups(session: Session, scheme_ids: Iterable[int]) -> set[Group]:
    """The peer categories and plans of these schemes."""
    groups: set[Group] = set()
    for batch in batched(scheme_ids, 1000):
        rows = session.execute(select(Scheme.category, Scheme.plan).where(Scheme.id.in_(batch)))
        for category, plan in rows:
            if (key := peer_category(category)) is not None:
                groups.add((key, plan))
    return groups


def _beats(entry: dict[str, Any]) -> bool:
    return Decimal(entry["cagr"]) > Decimal(entry["median"])


def benchmark(session: Session, groups: Iterable[Group]) -> int:
    """Set each window's category median and each snapshot's beats in `groups`, each a peer
    category and plan. The median at a month end is over the group's schemes with that window,
    the scheme itself included, leaving out options that pay out; it needs `MIN_PEERS` of them.
    Returns rows changed.
    """
    changed = 0
    texts = raw_categories(session.scalars(select(Scheme.category).distinct()))
    for key, plan in groups:
        plan_matches = Scheme.plan.is_(None) if plan is None else Scheme.plan == plan
        rows = session.execute(
            select(FundMetricSnapshot, Scheme.option)
            .join(Scheme, Scheme.id == FundMetricSnapshot.scheme_id)
            .where(Scheme.category.in_(texts[key]), plan_matches)
        ).all()
        returns: dict[tuple[int, str], list[Decimal]] = defaultdict(list)
        for snapshot, option in rows:
            if pays_out(option):
                continue
            for entry in snapshot.windows:
                returns[snapshot.horizon_years, entry["month_end"]].append(Decimal(entry["cagr"]))
        medians = {
            key: str(median(values)) for key, values in returns.items() if len(values) >= MIN_PEERS
        }
        for snapshot, _ in rows:
            windows = [
                {**entry, "median": medians.get((snapshot.horizon_years, entry["month_end"]))}
                for entry in snapshot.windows
            ]
            compared = [entry for entry in windows if entry["median"] is not None]
            beats = sum(1 for entry in compared if _beats(entry))
            if (windows, len(compared), beats) != (
                snapshot.windows,
                snapshot.benchmarked,
                snapshot.beats,
            ):
                snapshot.windows = windows
                snapshot.benchmarked = len(compared)
                snapshot.beats = beats
                changed += 1
    return changed


@dataclass(frozen=True)
class MetricsRun:
    live: int
    stopped: int
    computed: int
    removed: int
    benchmarked: int

    @property
    def rows_changed(self) -> int:
        return self.computed * len(HORIZONS) + self.removed + self.benchmarked


def compute_metrics(session: Session, now: datetime) -> MetricsRun:
    prints = fingerprints(session)
    if not prints:
        return MetricsRun(0, 0, 0, 0, 0)
    cutoff = stopped_before(max(p.as_of for p in prints.values()))
    live = {scheme_id: p for scheme_id, p in prints.items() if p.as_of >= cutoff}
    stored = _stored(session)
    changed = sorted(scheme_id for scheme_id, p in live.items() if stored.get(scheme_id) != p)
    gone = sorted(scheme_id for scheme_id in stored if scheme_id not in live)

    touched = _groups(session, [*changed, *gone])
    removed = 0
    for batch in batched(gone, 1000):
        statement = delete(FundMetricSnapshot).where(FundMetricSnapshot.scheme_id.in_(batch))
        removed += cast(CursorResult[Any], session.execute(statement)).rowcount
    for batch in batched(changed, _BATCH):
        since = earliest_needed(min(live[scheme_id].as_of for scheme_id in batch))
        navs = load_navs(session, batch, since)
        session.execute(delete(FundMetricSnapshot).where(FundMetricSnapshot.scheme_id.in_(batch)))
        rows = [
            row
            for scheme_id in batch
            for row in snapshot_rows(scheme_id, navs[scheme_id], live[scheme_id], now)
        ]
        session.execute(insert(FundMetricSnapshot), rows)
    session.flush()
    benchmarked = benchmark(session, touched)
    return MetricsRun(
        live=len(live),
        stopped=len(prints) - len(live),
        computed=len(changed),
        removed=removed,
        benchmarked=benchmarked,
    )


def fund_metrics(context: JobContext) -> int:
    return compute_metrics(context.session, context.started_at).rows_changed
