"""The files only Kushagra can supply, and when each falls due.

Some sources refuse this server or forbid automated collection, so he downloads their files and
uploads them. Each check here reads what AlphaPulse already holds and says whether the next file
is due, so the `suggestions` job can remind him once. An input he has never supplied is not due:
a reminder continues a habit and does not start one.
"""

import calendar
import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.holdings.broker import Reconciliation, checks
from alphapulse.models import CapList, IndexImport, IndexValuation, Instrument, NewsItem
from alphapulse.models.enums import NewsSource
from alphapulse.universe.importer import NIFTY_500

NIFTY_50 = "NIFTY 50"
# AMCs publish a month's portfolios by about the 10th of the next month. The monthly fetch runs
# on the 11th, so a day later only the files that need Kushagra are still missing.
AMC_DUE_DAY = 12
# NSE Indices has the last session of a month by the next working day.
PE_DUE_DAY = 3
# A month can end on a weekend or a holiday, so its last session is up to this many days early.
MONTH_END_SLACK = timedelta(days=5)
# AMFI publishes each half-year's list within five days of its end.
CAP_LIST_DUE_DAY = 6
# The Nifty 500 is reconstituted from the last working day of March and of September, and a
# file imported a few days before it takes effect still describes the new list.
INDEX_SLACK = timedelta(days=10)
# How long after RBI publishes a policy statement the reminder is still worth sending.
POLICY_WINDOW = timedelta(days=14)
POLICY_HEADING = "monetary policy statement"
# How many names a reminder lists. The inbox and Telegram both show them.
ITEMS_SHOWN = 12


class ManualInput(StrEnum):
    AMC_PORTFOLIOS = "amc_portfolios"
    NIFTY_PE = "nifty_pe"
    CAP_LIST = "cap_list"
    NIFTY_500_LIST = "nifty_500_list"
    RBI_POLICY = "rbi_policy"
    GROWW_TRADES = "groww_trades"


@dataclass(frozen=True)
class Due:
    input: ManualInput
    # Names this one occasion, so a reminder is sent once for it.
    period: str
    headline: str
    action: str
    # What is missing, or where to get it: AMC folders, holdings, a link.
    items: tuple[str, ...] = ()


def _month_before(day: date) -> date:
    """The last day of the month before `day`'s."""
    return day.replace(day=1) - timedelta(days=1)


def _month_name(day: date) -> str:
    return f"{calendar.month_name[day.month]} {day.year}"


def _shown(day: date) -> str:
    return f"{day.day} {calendar.month_abbr[day.month]} {day.year}"


def _listed(items: Sequence[str]) -> tuple[str, ...]:
    extra = len(items) - ITEMS_SHOWN
    return (*items[:ITEMS_SHOWN], *([f"and {extra} more"] if extra > 0 else []))


def _has_file(folder: Path) -> bool:
    return folder.is_dir() and any(folder.iterdir())


def amc_portfolios(today: date, store: Path | None) -> Due | None:
    """The AMCs that have supplied a file for some month and none for last month."""
    if store is None or today.day < AMC_DUE_DAY:
        return None
    month_end = _month_before(today)
    month = f"{month_end:%Y-%m}"
    try:
        folders = sorted(
            path
            for path in (store / "raw").iterdir()
            if path.is_dir() and any(_has_file(held) for held in path.iterdir())
        )
        missing = [folder.name for folder in folders if not _has_file(folder / month)]
    except OSError:
        return None
    if not missing:
        return None
    if len(missing) == len(folders):
        # No AMC is stored for the month, so the monthly fetch has not run. Naming every AMC
        # would bury the few that need Kushagra.
        return Due(
            ManualInput.AMC_PORTFOLIOS,
            f"{month}:fetch",
            f"No AMC portfolio file for {_month_name(month_end)} is in the store",
            "Run the monthly fetch for the mutual fund consensus store. It names the AMCs "
            "whose files need saving by hand.",
        )
    count = len(missing)
    return Due(
        ManualInput.AMC_PORTFOLIOS,
        month,
        f"{_month_name(month_end)} portfolio files are missing for "
        f"{count} {'AMC' if count == 1 else 'AMCs'}",
        "Save each AMC's monthly portfolio file from its own site into its folder in the "
        "mutual fund consensus store, then run the monthly build.",
        _listed(missing),
    )


def nifty_pe(session: Session, today: date) -> Due | None:
    if today.day < PE_DUE_DAY:
        return None
    latest = session.scalar(
        select(func.max(IndexValuation.day)).where(IndexValuation.index_code == NIFTY_50)
    )
    month_end = _month_before(today)
    if latest is None or latest >= month_end - MONTH_END_SLACK:
        return None
    return Due(
        ManualInput.NIFTY_PE,
        f"{month_end:%Y-%m}",
        f"The Nifty 50 P/E file for {_month_name(month_end)} is due",
        "Download Nifty 50's historical P/E, P/B and dividend yield from niftyindices.com, from "
        f"{_shown(latest + timedelta(days=1))} to the end of last month, and upload it on "
        "Research, Market.",
    )


def _latest_half_year(today: date) -> date:
    """The end of the latest half-year whose list AMFI has had time to publish."""
    if (today.month, today.day) >= (7, CAP_LIST_DUE_DAY):
        return date(today.year, 6, 30)
    if (today.month, today.day) >= (1, CAP_LIST_DUE_DAY):
        return date(today.year - 1, 12, 31)
    return date(today.year - 1, 6, 30)


def cap_list(session: Session, today: date) -> Due | None:
    latest = session.scalar(select(func.max(CapList.period_end)))
    expected = _latest_half_year(today)
    if latest is None or latest >= expected:
        return None
    return Due(
        ManualInput.CAP_LIST,
        expected.isoformat(),
        f"AMFI's market-cap list for the half-year to {_shown(expected)} is due",
        "Download AMFI's average market capitalisation list for that half-year and upload it "
        "on Sectors.",
    )


def _latest_reconstitution(today: date) -> date:
    if today.month >= 10:
        return date(today.year, 9, 30)
    if today.month >= 4:
        return date(today.year, 3, 31)
    return date(today.year - 1, 9, 30)


def nifty_500_list(session: Session, today: date) -> Due | None:
    latest = session.scalar(
        select(func.max(IndexImport.as_of)).where(IndexImport.index_code == NIFTY_500)
    )
    expected = _latest_reconstitution(today)
    if latest is None or latest >= expected - INDEX_SLACK:
        return None
    return Due(
        ManualInput.NIFTY_500_LIST,
        expected.isoformat(),
        f"The Nifty 500 list as reconstituted on {_shown(expected)} is due",
        "Download the Nifty 500 constituent list from niftyindices.com and upload it on Sectors.",
    )


def rbi_policy(session: Session, now: datetime) -> list[Due]:
    """Each policy statement RBI's press release feed carried in the last two weeks."""
    items = session.scalars(
        select(NewsItem)
        .where(
            NewsItem.source == NewsSource.RBI_PRESS_RELEASES,
            NewsItem.heading.ilike(f"%{POLICY_HEADING}%"),
            NewsItem.published_at > now - POLICY_WINDOW,
        )
        .order_by(NewsItem.published_at, NewsItem.id)
    )
    return [
        Due(
            ManualInput.RBI_POLICY,
            f"{item.published_at.astimezone(IST).date().isoformat()}:{item.id}",
            "RBI published a monetary policy statement on "
            f"{_shown(item.published_at.astimezone(IST).date())}",
            "Open RBI's page, save the statement's PDF and upload it to Sources.",
            (item.link,),
        )
        for item in items
    ]


def groww_trades(session: Session) -> Due | None:
    """The holdings whose lots do not add up to what Groww holds. The period is a digest of
    them and their quantities, so a trade brings a new reminder and a standing gap does not.
    """
    found = {
        instrument_id: check
        for instrument_id, check in checks(session).items()
        if check.status is not Reconciliation.RECONCILED
    }
    if not found:
        return None
    names = dict(
        session.execute(
            select(Instrument.id, func.coalesce(Instrument.symbol, Instrument.name)).where(
                Instrument.id.in_(found)
            )
        ).all()
    )
    state = ";".join(
        f"{instrument_id}:{check.reported.normalize()}:{check.held}"
        for instrument_id, check in sorted(found.items())
    )
    count = len(found)
    return Due(
        ManualInput.GROWW_TRADES,
        hashlib.sha256(state.encode()).hexdigest()[:16],
        f"{count} Groww {'holding does' if count == 1 else 'holdings do'} not match "
        f"{'its' if count == 1 else 'their'} lots",
        "Export your order history from Groww, from before the first trade that is missing to "
        "today, and import it so each holding has its lots.",
        _listed(sorted(names[instrument_id] for instrument_id in found)),
    )


def due(session: Session, now: datetime, amc_store: Path | None) -> list[Due]:
    """Every input due at `now`, in a fixed order."""
    today = now.astimezone(IST).date()
    single: Sequence[Callable[[], Due | None]] = (
        lambda: amc_portfolios(today, amc_store),
        lambda: nifty_pe(session, today),
        lambda: cap_list(session, today),
        lambda: nifty_500_list(session, today),
        lambda: groww_trades(session),
    )
    found = [reminder for reminder in (read() for read in single) if reminder is not None]
    return [*found, *rbi_policy(session, now)]
