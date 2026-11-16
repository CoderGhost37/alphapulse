"""Backfills NAV history from AMFI's history download, one AMC and one window at a time.

Each window is a row in `amfi_history_window`, committed as soon as it is done, so a rerun after
a crash or a failure fetches only the windows still missing. Requests are spaced by a delay, and
the first failure stops the run rather than pressing on against a server that is refusing.

History fills gaps only (see `Authority.HISTORY`): it never renames a scheme or overwrites a NAV
that the daily file stored.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta

import httpx2
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.amfi.http import AmfiResponseError, fetch_history
from alphapulse.amfi.parse import HISTORY, HeaderMismatchError, parse
from alphapulse.amfi.store import Authority, write_rows
from alphapulse.clock import Clock
from alphapulse.jobs import ledger
from alphapulse.models import AmfiHistoryWindow
from alphapulse.models.enums import HistoryWindowStatus, Source
from alphapulse.raw_store import RawStore

ACTOR = "amfi_history"
# AMFI documents 90 days inclusive. The server took 92 in the spike and redirected at 128.
MAX_WINDOW = timedelta(days=90)
_LOCK = "amfi_history_backfill"


@dataclass(frozen=True)
class Scope:
    amc_id: int
    start: date
    end: date
    # Store only these schemes' NAVs. Empty stores every scheme the AMC lists.
    scheme_codes: tuple[int, ...] = ()


@dataclass(frozen=True)
class WindowOutcome:
    from_date: date
    to_date: date
    status: HistoryWindowStatus
    # False when the window was done on an earlier run and was not fetched again.
    fetched: bool
    rows_changed: int | None = None
    disagreements: int | None = None
    error: str | None = None


class BackfillBusyError(Exception):
    pass


def plan_windows(start: date, end: date) -> Iterator[tuple[date, date]]:
    if end < start:
        raise ValueError(f"the end {end} is before the start {start}")
    while start <= end:
        last = min(start + MAX_WINDOW - timedelta(days=1), end)
        yield start, last
        start = last + timedelta(days=1)


def _windows(session: Session, scope: Scope) -> list[AmfiHistoryWindow]:
    codes = sorted(set(scope.scheme_codes))
    planned = [
        {"amc_id": scope.amc_id, "from_date": first, "to_date": last, "scheme_codes": codes}
        for first, last in plan_windows(scope.start, scope.end)
    ]
    session.execute(insert(AmfiHistoryWindow).on_conflict_do_nothing(), planned)
    session.commit()
    return list(
        session.scalars(
            select(AmfiHistoryWindow)
            .where(
                AmfiHistoryWindow.amc_id == scope.amc_id,
                AmfiHistoryWindow.scheme_codes == codes,
                AmfiHistoryWindow.from_date >= scope.start,
                AmfiHistoryWindow.to_date <= scope.end,
            )
            .order_by(AmfiHistoryWindow.from_date)
        )
    )


def _run_window(
    session: Session,
    window: AmfiHistoryWindow,
    client: httpx2.Client,
    store: RawStore,
    clock: Clock,
) -> WindowOutcome:
    try:
        download = fetch_history(client, window.amc_id, window.from_date, window.to_date)
        fetched_at = clock()
        artifact = store.put(
            session,
            source=Source.AMFI,
            name=download.url,
            content=download.content,
            content_type=download.content_type,
            fetched_at=fetched_at,
        )
        parsed = parse(download.content, HISTORY)
    except (AmfiResponseError, HeaderMismatchError, httpx2.HTTPError) as error:
        session.rollback()
        window.attempts += 1
        window.status = HistoryWindowStatus.FAILED
        window.error = f"{type(error).__name__}: {error}"
        window.finished_at = clock()
        session.commit()
        return WindowOutcome(
            window.from_date, window.to_date, window.status, True, error=window.error
        )
    wanted = set(window.scheme_codes)
    rows = [row for row in parsed.rows if not wanted or row.scheme.amfi_code in wanted]
    result = write_rows(
        session,
        rows,
        artifact_id=artifact.id,
        authority=Authority.HISTORY,
        actor=ACTOR,
        at=fetched_at,
    )
    window.attempts += 1
    window.status = HistoryWindowStatus.DONE
    window.raw_artifact_id = artifact.id
    window.rows_changed = result.rows_changed
    window.disagreements = result.navs_disagreeing
    window.error = None
    window.finished_at = fetched_at
    session.commit()
    return WindowOutcome(
        window.from_date,
        window.to_date,
        window.status,
        True,
        rows_changed=result.rows_changed,
        disagreements=result.navs_disagreeing,
    )


def backfill(
    session: Session,
    scope: Scope,
    *,
    client: httpx2.Client,
    store: RawStore,
    clock: Clock,
    sleep: Callable[[float], None],
    delay_seconds: float,
) -> list[WindowOutcome]:
    """Fetch every window of `scope` not yet done, in date order, stopping at the first failure.

    `session` must be bound to one connection, since the backfill lock is held on it.
    """
    if not ledger.try_lock(session.connection(), _LOCK):
        raise BackfillBusyError("another history backfill is running")
    try:
        outcomes: list[WindowOutcome] = []
        requested = False
        for window in _windows(session, scope):
            if window.status is HistoryWindowStatus.DONE:
                outcomes.append(
                    WindowOutcome(
                        window.from_date,
                        window.to_date,
                        window.status,
                        False,
                        rows_changed=window.rows_changed,
                        disagreements=window.disagreements,
                    )
                )
                continue
            if requested:
                sleep(delay_seconds)
            requested = True
            outcome = _run_window(session, window, client, store, clock)
            outcomes.append(outcome)
            if outcome.status is HistoryWindowStatus.FAILED:
                break
        return outcomes
    finally:
        session.rollback()
        ledger.unlock(session.connection(), _LOCK)
