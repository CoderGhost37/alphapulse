"""Health checks on each NAVAll.txt fetch, as pure functions of counts the job gathers.

They were designed from the real file (docs/spikes/amfi/findings.md): its newest date can be a
Sunday that only liquid and overnight funds publish for, and about 39% of its rows are closed
schemes still listed with an old NAV. So freshness counts schemes that have the expected
business day's NAV among those still publishing, never the file's newest date.

A failed check flags the fetch for the System screen. It never rejects data or fails the run.
"""

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from alphapulse.amfi.store import NavMove
from alphapulse.clock import IST
from alphapulse.market_calendar import Calendar

ROW_COUNT_TOLERANCE = Decimal("0.10")
NAV_MOVE_LIMIT = Decimal("0.10")
FRESH_SHARE = Decimal("0.90")
# A scheme still publishes if its latest NAV is this close to the expected business day.
PUBLISHING_WINDOW = timedelta(days=7)
DORMANT_AFTER = timedelta(days=30)
DORMANT_JUMP = 100
# SEBI requires AMCs to upload each business day's NAV to AMFI by 23:00 IST that day.
NAV_DEADLINE = time(23, 0)
_MOVES_SHOWN = 20


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


class CheckResult(BaseModel):
    name: str
    outcome: Outcome
    summary: str
    details: dict[str, Any] = {}


def business_date(now: datetime, calendar: Calendar) -> date:
    """The latest trading day on or before `now`'s IST date."""
    today = now.astimezone(IST).date()
    return today if calendar.is_trading_day(today) else calendar.previous_trading_day(today)


def expected_nav_date(now: datetime, calendar: Calendar) -> date:
    """The latest business day whose NAVs are due by `now`."""
    local = now.astimezone(IST)
    if calendar.is_trading_day(local.date()) and local.time() >= NAV_DEADLINE:
        return local.date()
    return calendar.previous_trading_day(local.date())


def _share(part: int, whole: int) -> Decimal:
    return (Decimal(part) / Decimal(whole)).quantize(Decimal("0.0001"))


def row_count(rows: int | None, previous_rows: int | None) -> CheckResult:
    name = "row_count"
    if rows is None:
        return CheckResult(name=name, outcome=Outcome.SKIPPED, summary="File unchanged (304).")
    if not previous_rows:
        return CheckResult(
            name=name,
            outcome=Outcome.SKIPPED,
            summary=f"{rows} rows. No earlier file to compare with.",
            details={"rows": rows},
        )
    change = _share(rows - previous_rows, previous_rows)
    passed = abs(change) <= ROW_COUNT_TOLERANCE
    return CheckResult(
        name=name,
        outcome=Outcome.PASSED if passed else Outcome.FAILED,
        summary=f"{rows} rows against {previous_rows} in the previous file ({change:+.2%}).",
        details={
            "rows": rows,
            "previous_rows": previous_rows,
            "change": str(change),
            "tolerance": str(ROW_COUNT_TOLERANCE),
        },
    )


def nav_moves(moves: Sequence[NavMove] | None) -> CheckResult:
    name = "nav_moves"
    if moves is None:
        return CheckResult(name=name, outcome=Outcome.SKIPPED, summary="File unchanged (304).")
    flagged = sorted(
        (move for move in moves if abs(move.change) > NAV_MOVE_LIMIT),
        key=lambda move: abs(move.change),
        reverse=True,
    )
    return CheckResult(
        name=name,
        outcome=Outcome.FAILED if flagged else Outcome.PASSED,
        summary=f"{len(flagged)} of {len(moves)} new NAVs moved more than "
        f"{NAV_MOVE_LIMIT:.0%} from the previous NAV. Flagged, still stored.",
        details={
            "compared": len(moves),
            "flagged": len(flagged),
            "limit": str(NAV_MOVE_LIMIT),
            "largest": [
                {
                    "amfi_code": move.amfi_code,
                    "name": move.name,
                    "nav_date": move.nav_date.isoformat(),
                    "nav": str(move.nav),
                    "previous_date": move.previous_date.isoformat(),
                    "previous_nav": str(move.previous_nav),
                    "change": str(move.change.quantize(Decimal("0.0001"))),
                }
                for move in flagged[:_MOVES_SHOWN]
            ],
        },
    )


def freshness(
    latest: Sequence[date | None], expected: date, years_without_holidays: Sequence[int]
) -> CheckResult:
    """`latest` holds each scheme's latest stored NAV date, None for a scheme with none."""
    publishing_since = expected - PUBLISHING_WINDOW
    publishing = sum(1 for day in latest if day is not None and day >= publishing_since)
    fresh = sum(1 for day in latest if day is not None and day >= expected)
    details: dict[str, Any] = {
        "expected_nav_date": expected.isoformat(),
        "fresh": fresh,
        "publishing": publishing,
        "required_share": str(FRESH_SHARE),
    }
    notes = []
    if years_without_holidays:
        years = ", ".join(map(str, years_without_holidays))
        notes.append(
            f"No holiday list is loaded for {years}, so a weekday holiday counts as a business "
            "day and can read as stale."
        )
        details["years_without_holidays"] = list(years_without_holidays)
    if not publishing:
        summary = f"No scheme has a NAV within {PUBLISHING_WINDOW.days} days of {expected}."
        return CheckResult(
            name="freshness",
            outcome=Outcome.FAILED,
            summary=" ".join([summary, *notes]),
            details=details,
        )
    share = _share(fresh, publishing)
    details["share"] = str(share)
    summary = f"{fresh} of {publishing} publishing schemes ({share:.1%}) have a NAV for {expected}."
    return CheckResult(
        name="freshness",
        outcome=Outcome.PASSED if share >= FRESH_SHARE else Outcome.FAILED,
        summary=" ".join([summary, *notes]),
        details=details,
    )


def dormant_count(latest: Sequence[date | None], expected: date) -> int:
    cutoff = expected - DORMANT_AFTER
    return sum(1 for day in latest if day is not None and day < cutoff)


def dormant(
    latest: Sequence[date | None], expected: date, previous_dormant: int | None
) -> CheckResult:
    count = dormant_count(latest, expected)
    without_nav = sum(1 for day in latest if day is None)
    details: dict[str, Any] = {
        "dormant": count,
        "without_nav": without_nav,
        "dormant_after_days": DORMANT_AFTER.days,
        "previous_dormant": previous_dormant,
        "allowed_jump": DORMANT_JUMP,
    }
    summary = (
        f"{count} schemes have no NAV in the {DORMANT_AFTER.days} days before {expected} and "
        f"{without_nav} have never had one. Closed and matured schemes stay listed, so a "
        "large steady count is normal."
    )
    if previous_dormant is None:
        return CheckResult(name="dormant", outcome=Outcome.PASSED, summary=summary, details=details)
    jump = count - previous_dormant
    if jump > DORMANT_JUMP:
        summary += f" {jump} went dormant since the previous fetch, more than {DORMANT_JUMP}."
    return CheckResult(
        name="dormant",
        outcome=Outcome.FAILED if jump > DORMANT_JUMP else Outcome.PASSED,
        summary=summary,
        details=details,
    )
