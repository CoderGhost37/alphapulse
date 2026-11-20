"""Quarterly and yearly income statements from Upstox for the current Nifty 500 members.

Upstox sends only the latest 4 quarters and 4 years, so AlphaPulse keeps every value it sees:
revenue, operating profit and net profit in crore, exactly as sent. A value seen before writes
nothing; a changed one (a restatement) adds a row known from this run, and the old row stays.
Consolidated statements are read first. Standalone ones are read too when the consolidated
statement has no periods or its newest period is stale, as for a company whose consolidated
accounts stopped years ago, and both are stored as sent. Each member commits on its own, so a
stopped run keeps what it stored and the next run converges.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Engine, insert, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import FundamentalSnapshot
from alphapulse.models.enums import (
    FundamentalLine,
    PeriodKind,
    Source,
    Statement,
    StatementBasis,
)
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox.catalogue import nifty_500_members
from alphapulse.upstox.client import IncomeStatement, UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxRefusedError, UpstoxResponseError
from alphapulse.upstox.keys import EquityKey

log = logging.getLogger(__name__)

ARTIFACT_TYPE = "application/json"
# A newest period ending more than this many months before the IST month asked is stale: the
# next one should long be out. A quarter ending Jun 2026 is current until Dec 2026, and a year
# ending Mar 2026 until Sep 2027.
STALE_MONTHS = {PeriodKind.QUARTERLY: 6, PeriodKind.YEARLY: 18}


class FundamentalsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Member:
    instrument_id: int
    key: EquityKey


@dataclass(frozen=True)
class Checked:
    """What one member's statements gave: each period kind and basis with periods, how many
    period kinds had a stale consolidated statement, and the rows this run added, `restated` of
    them changing a value already known.
    """

    read: frozenset[tuple[PeriodKind, StatementBasis]]
    stale: int = 0
    rows: int = 0
    restated: int = 0


def is_stale(month: date, kind: PeriodKind, at: datetime) -> bool:
    asked = at.astimezone(IST).date()
    return (asked.year - month.year) * 12 + asked.month - month.month > STALE_MONTHS[kind]


def is_current(statement: IncomeStatement, at: datetime) -> bool:
    if not statement.values:
        return False
    newest = max(month for month, _ in statement.values)
    return not is_stale(newest, statement.period_kind, at)


def read_statements(
    client: UpstoxClient, isin: str, kind: PeriodKind, at: datetime
) -> list[IncomeStatement]:
    """The consolidated statement, and the standalone one unless consolidated is current. Only
    statements with periods are returned.
    """
    consolidated = client.income_statement(isin, StatementBasis.CONSOLIDATED, kind)
    if is_current(consolidated, at):
        return [consolidated]
    standalone = client.income_statement(isin, StatementBasis.STANDALONE, kind)
    return [statement for statement in (consolidated, standalone) if statement.values]


def known_values(
    session: Session, member: Member, basis: StatementBasis, kind: PeriodKind
) -> dict[tuple[date, FundamentalLine], Decimal]:
    """Each period and line's value as known now. Rows come oldest first, so the latest wins."""
    row = FundamentalSnapshot
    rows = session.execute(
        select(row.period_month, row.line, row.value)
        .where(
            row.instrument_id == member.instrument_id,
            row.statement == Statement.INCOME,
            row.basis == basis,
            row.period_kind == kind,
        )
        .order_by(row.known_from)
    )
    return {(month, line): value for month, line, value in rows}


def write(
    session: Session,
    store: RawStore,
    member: Member,
    statement: IncomeStatement,
    now: datetime,
) -> tuple[int, int]:
    """Add each new or changed value and return how many rows were added and restated."""
    known = known_values(session, member, statement.basis, statement.period_kind)
    changed = {
        key: value for key, value in sorted(statement.values.items()) if known.get(key) != value
    }
    if not changed:
        return 0, 0
    artifact = store.put(
        session,
        source=Source.UPSTOX,
        name=f"GET {statement.path}",
        content=statement.body,
        content_type=ARTIFACT_TYPE,
        fetched_at=now,
    )
    session.execute(
        insert(FundamentalSnapshot),
        [
            {
                "instrument_id": member.instrument_id,
                "statement": Statement.INCOME,
                "basis": statement.basis,
                "period_kind": statement.period_kind,
                "period_month": month,
                "line": line,
                "known_from": now,
                "value": value,
                "raw_artifact_id": artifact.id,
            }
            for (month, line), value in changed.items()
        ],
    )
    return len(changed), sum(1 for key in changed if key in known)


def refresh(
    engine: Engine, client: UpstoxClient, store: RawStore, member: Member, now: datetime
) -> Checked:
    statements = [
        statement
        for kind in PeriodKind
        for statement in read_statements(client, member.key.isin, kind, now)
    ]
    with Session(engine) as session, session.begin():
        written = [write(session, store, member, statement, now) for statement in statements]
    return Checked(
        frozenset((statement.period_kind, statement.basis) for statement in statements),
        sum(
            1
            for statement in statements
            if statement.basis == StatementBasis.CONSOLIDATED and not is_current(statement, now)
        ),
        sum(rows for rows, _ in written),
        sum(restated for _, restated in written),
    )


def refresh_all(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    engine, now = context.engine, context.started_at
    with Session(engine) as session:
        found, not_on_upstox = nifty_500_members(session)
    members = [Member(id_, key) for id_, key in found]
    checked: list[Checked] = []
    failed: list[str] = []
    try:
        for member in members:
            try:
                checked.append(refresh(engine, client, store, member, now))
            except (UpstoxResponseError, UpstoxRefusedError) as error:
                reason = {"isin": member.key.isin, "reason": str(error)}
                log.warning("fundamentals failed for one member", extra=reason)
                failed.append(member.key.isin)
    finally:
        log.info(
            "fundamentals stored",
            extra={
                "members": len(members),
                "with_data": sum(1 for c in checked if c.read),
                "standalone": sum(
                    1 for c in checked if any(b == StatementBasis.STANDALONE for _, b in c.read)
                ),
                "stale_consolidated": sum(c.stale for c in checked),
                "empty": sum(1 for c in checked if not c.read),
                "failed": len(failed),
                "not_reached": len(members) - len(checked) - len(failed),
                "not_on_upstox": len(not_on_upstox),
                "rows": sum(c.rows for c in checked),
                "restated": sum(c.restated for c in checked),
                "requests": client.requests_sent,
            },
        )
    if failed:
        raise FundamentalsError(
            f"{len(failed)} of {len(members)} members failed, the rest are stored: "
            + ", ".join(failed)
        )
    return sum(c.rows for c in checked)


def fundamentals(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return refresh_all(context, client, RawStore(settings.raw_data_dir))
