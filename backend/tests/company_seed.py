"""Nifty 500 members with hand-made yearly statements, EPS and shareholding patterns, for the
company metric and score tests.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.companies.metrics import StatementLine
from alphapulse.models import (
    FundamentalSnapshot,
    Instrument,
    ListedActionSnapshot,
    PerShareSnapshot,
    ShareholdingSnapshot,
)
from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    ListedAction,
    PeriodKind,
    PerShareLine,
    Source,
    Statement,
    StatementBasis,
)
from alphapulse.raw_store import RawStore
from alphapulse.universe.importer import NIFTY_500, import_constituents

# 10:00 IST on Friday 20 Nov 2026: a latest year ending Mar 2026 is current, Mar 2025 is stale.
NOW = datetime(2026, 11, 20, 4, 30, tzinfo=UTC)
EARLY = datetime(2026, 6, 1, tzinfo=UTC)
LATER = NOW + timedelta(seconds=1)
Y0, Y1, Y2, Y3 = (date(year, 3, 1) for year in (2026, 2025, 2024, 2023))
NET_PROFIT = (Statement.INCOME, FundamentalLine.NET_PROFIT)

INDUSTRIES = {
    "it": "Information Technology",
    "capital_goods": "Capital Goods",
    "banks": "Financial Services",
}

# Values in crore (or rupees for EPS, percent for holdings) by period month, as text.
ByMonth = Mapping[date, str]
Lines = Mapping[StatementLine, ByMonth]


def add_members(session: Session, store: RawStore, sectors: Sequence[str]) -> list[int]:
    """One Nifty 500 member per entry, named Company n with symbol Sn; their ids in order."""
    rows = "".join(
        f"Company {n}{' Bank' if sector == 'banks' else ''},{INDUSTRIES[sector]},S{n},EQ,"
        f"INE{n:08d}0\n"
        for n, sector in enumerate(sectors, start=1)
    )
    import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=date(2026, 9, 30),
        file_name="ind_nifty500list.csv",
        content=f"Company Name,Industry,Symbol,Series,ISIN Code\n{rows}".encode(),
        now=NOW,
    )
    ids = dict(session.execute(select(Instrument.isin, Instrument.id)).all())
    return [ids[f"INE{n:08d}0"] for n in range(1, len(sectors) + 1)]


def artifact(session: Session, store: RawStore) -> int:
    return store.put(
        session,
        source=Source.UPSTOX,
        name="GET /v2/fundamentals",
        content=b"{}",
        content_type="application/json",
        fetched_at=EARLY,
    ).id


def add_lines(
    session: Session,
    artifact_id: int,
    instrument_id: int,
    lines: Lines,
    *,
    basis: StatementBasis = StatementBasis.CONSOLIDATED,
    known_from: datetime = EARLY,
) -> None:
    session.add_all(
        FundamentalSnapshot(
            instrument_id=instrument_id,
            statement=statement,
            basis=basis,
            period_kind=PeriodKind.YEARLY,
            period_month=month,
            line=line,
            known_from=known_from,
            value=Decimal(value),
            raw_artifact_id=artifact_id,
        )
        for (statement, line), values in lines.items()
        for month, value in values.items()
    )
    session.flush()


def add_eps(
    session: Session,
    artifact_id: int,
    instrument_id: int,
    eps: Mapping[PerShareLine, ByMonth],
    *,
    basis: StatementBasis = StatementBasis.CONSOLIDATED,
) -> None:
    session.add_all(
        PerShareSnapshot(
            instrument_id=instrument_id,
            basis=basis,
            period_month=month,
            line=line,
            known_from=EARLY,
            rupees=Decimal(value),
            raw_artifact_id=artifact_id,
        )
        for line, values in eps.items()
        for month, value in values.items()
    )
    session.flush()


def add_promoters(
    session: Session, artifact_id: int, instrument_id: int, percents: ByMonth
) -> None:
    session.add_all(
        ShareholdingSnapshot(
            instrument_id=instrument_id,
            period_month=month,
            holder=Holder.PROMOTERS,
            known_from=EARLY,
            percent=Decimal(value),
            raw_artifact_id=artifact_id,
        )
        for month, value in percents.items()
    )
    session.flush()


def add_bonus(
    session: Session,
    artifact_id: int,
    instrument_id: int,
    ex_date: date,
    *,
    new: int = 1,
    held: int = 1,
    known_from: datetime = EARLY,
) -> None:
    session.add(
        ListedActionSnapshot(
            instrument_id=instrument_id,
            kind=ListedAction.BONUS,
            ex_date=ex_date,
            announced_on=ex_date - timedelta(days=40),
            dividend_type="",
            known_from=known_from,
            record_date=ex_date,
            ratio_from=held,
            ratio_to=new,
            rupees=None,
            details=f"Bonus issue of equity shares in the ratio of {new}:{held}.",
            raw_artifact_id=artifact_id,
        )
    )
    session.flush()
