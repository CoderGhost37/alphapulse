"""Writes parsed AMFI rows into `scheme` and `nav_snapshot`.

Every stored fact a file changes gets an `audit_log` entry with its before and after values, so
a renamed scheme or a corrected NAV is visible rather than silently overwritten.
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, cast

import psycopg
from sqlalchemy import insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from alphapulse.amfi.parse import NavRow, SchemeFacts
from alphapulse.models import AuditLog, Scheme

_TRACKED = (
    "name",
    "plan",
    "option",
    "isin_payout_or_growth",
    "isin_reinvestment",
    "amc",
    "category",
)
# A previous NAV older than this is not "yesterday's", so no one-day move is computed from it.
_MOVE_GAP_DAYS = 7


class Authority(StrEnum):
    """How far a file's facts override stored ones."""

    # NAVAll.txt is AMFI's current word: its scheme details and NAVs replace stored ones.
    LATEST = "latest"
    # The history download fills gaps only. Its `NAV Name` column is not NAVAll's scheme name,
    # and its NAVs may be rounded differently, so it never overwrites.
    HISTORY = "history"


@dataclass(frozen=True)
class NavMove:
    """A newly written NAV next to the scheme's previous stored one."""

    amfi_code: int
    name: str
    nav_date: date
    nav: Decimal
    previous_date: date
    previous_nav: Decimal

    @property
    def change(self) -> Decimal:
        return self.nav / self.previous_nav - 1


@dataclass(frozen=True)
class WriteResult:
    schemes_added: int
    schemes_changed: int
    navs_added: int
    navs_corrected: int
    # Stored NAVs a HISTORY file disagreed with. The stored value is kept.
    navs_disagreeing: int
    # Filled for a LATEST write only.
    moves: tuple[NavMove, ...]

    @property
    def rows_changed(self) -> int:
        return self.schemes_added + self.schemes_changed + self.navs_added + self.navs_corrected


def _facts_of(row: Any) -> dict[str, Any]:
    return {field: getattr(row, field) for field in _TRACKED}


def _scheme_columns() -> list[Any]:
    return [getattr(Scheme, field) for field in _TRACKED]


def _audit_value(value: object) -> object:
    return value if value is None or isinstance(value, int) else str(value)


def _write_schemes(
    session: Session,
    schemes: Sequence[SchemeFacts],
    authority: Authority,
    actor: str,
    at: datetime,
) -> tuple[dict[int, int], int, int]:
    """Returns scheme ids by AMFI code, and how many schemes were added and changed."""
    stored = {
        row.amfi_code: row
        for row in session.execute(select(Scheme.id, Scheme.amfi_code, *_scheme_columns()))
    }
    added = [asdict(facts) for facts in schemes if facts.amfi_code not in stored]
    if added:
        session.execute(pg_insert(Scheme).on_conflict_do_nothing(), added)

    changes: list[dict[str, Any]] = []
    audits: list[dict[str, Any]] = []
    if authority is Authority.LATEST:
        for facts in schemes:
            old = stored.get(facts.amfi_code)
            if old is None:
                continue
            before, after = _facts_of(old), _facts_of(facts)
            changed = [field for field in _TRACKED if before[field] != after[field]]
            if not changed:
                continue
            changes.append({"id": old.id, **{field: after[field] for field in changed}})
            audits.append(
                {
                    "occurred_at": at,
                    "actor": actor,
                    "action": "scheme_changed",
                    "entity_type": "scheme",
                    "entity_id": str(facts.amfi_code),
                    "before": {field: _audit_value(before[field]) for field in changed},
                    "after": {field: _audit_value(after[field]) for field in changed},
                }
            )
        if changes:
            session.execute(update(Scheme), changes)
            session.execute(insert(AuditLog), audits)

    codes = [facts.amfi_code for facts in schemes]
    ids = {
        code: scheme_id
        for code, scheme_id in session.execute(
            select(Scheme.amfi_code, Scheme.id).where(Scheme.amfi_code.in_(codes))
        )
    }
    return ids, len(added), len(changes)


def _load_incoming(session: Session, navs: Sequence[tuple[int, date, Decimal]]) -> None:
    session.execute(text("DROP TABLE IF EXISTS incoming_nav"))
    session.execute(
        text(
            "CREATE TEMP TABLE incoming_nav (scheme_id integer, nav_date date, "
            "nav numeric(20, 8), PRIMARY KEY (scheme_id, nav_date)) ON COMMIT DROP"
        )
    )
    connection = cast(psycopg.Connection[Any], session.connection().connection.driver_connection)
    with (
        connection.cursor() as cursor,
        cursor.copy("COPY incoming_nav (scheme_id, nav_date, nav) FROM STDIN") as copy,
    ):
        for nav in navs:
            copy.write_row(nav)


_CORRECTIONS = text(
    """
    SELECT s.amfi_code, i.nav_date, n.nav AS before, i.nav AS after
    FROM incoming_nav i
    JOIN nav_snapshot n USING (scheme_id, nav_date)
    JOIN scheme s ON s.id = i.scheme_id
    WHERE n.nav <> i.nav
    ORDER BY s.amfi_code, i.nav_date
    """
)

_MOVES = text(
    """
    SELECT s.amfi_code, s.name, i.nav_date, i.nav, p.nav_date AS previous_date,
           p.nav AS previous_nav
    FROM incoming_nav i
    JOIN scheme s ON s.id = i.scheme_id
    LEFT JOIN nav_snapshot cur USING (scheme_id, nav_date)
    CROSS JOIN LATERAL (
        SELECT nav_date, nav FROM nav_snapshot p
        WHERE p.scheme_id = i.scheme_id AND p.nav_date < i.nav_date
        ORDER BY p.nav_date DESC LIMIT 1
    ) p
    WHERE cur.nav IS DISTINCT FROM i.nav AND p.nav_date >= i.nav_date - :gap
    """
)

_UPSERT_LATEST = text(
    """
    INSERT INTO nav_snapshot (scheme_id, nav_date, nav, raw_artifact_id)
    SELECT scheme_id, nav_date, nav, :artifact FROM incoming_nav
    ON CONFLICT (scheme_id, nav_date) DO UPDATE
        SET nav = excluded.nav, raw_artifact_id = excluded.raw_artifact_id
        WHERE nav_snapshot.nav <> excluded.nav
    RETURNING xmax = 0 AS inserted
    """
)

_INSERT_HISTORY = text(
    """
    INSERT INTO nav_snapshot (scheme_id, nav_date, nav, raw_artifact_id)
    SELECT scheme_id, nav_date, nav, :artifact FROM incoming_nav
    ON CONFLICT (scheme_id, nav_date) DO NOTHING
    RETURNING 1
    """
)


def write_rows(
    session: Session,
    rows: Sequence[NavRow],
    *,
    artifact_id: int,
    authority: Authority,
    actor: str,
    at: datetime,
) -> WriteResult:
    """Upsert the rows' schemes and NAVs. A row with no NAV still upserts its scheme."""
    latest_facts = {row.scheme.amfi_code: row.scheme for row in rows}
    ids, schemes_added, schemes_changed = _write_schemes(
        session, list(latest_facts.values()), authority, actor, at
    )
    navs = [
        (ids[row.scheme.amfi_code], row.nav_date, row.nav) for row in rows if row.nav is not None
    ]
    _load_incoming(session, navs)

    corrections = session.execute(_CORRECTIONS).all()
    if authority is Authority.HISTORY:
        added = len(session.execute(_INSERT_HISTORY, {"artifact": artifact_id}).all())
        return WriteResult(schemes_added, schemes_changed, added, 0, len(corrections), ())

    moves = tuple(
        NavMove(**row._mapping) for row in session.execute(_MOVES, {"gap": _MOVE_GAP_DAYS})
    )
    written = session.execute(_UPSERT_LATEST, {"artifact": artifact_id}).scalars().all()
    if corrections:
        session.execute(
            insert(AuditLog),
            [
                {
                    "occurred_at": at,
                    "actor": actor,
                    "action": "nav_corrected",
                    "entity_type": "nav_snapshot",
                    "entity_id": f"{code}:{nav_date.isoformat()}",
                    "before": {"nav": str(before)},
                    "after": {"nav": str(after), "raw_artifact_id": artifact_id},
                }
                for code, nav_date, before, after in corrections
            ],
        )
    navs_added = sum(1 for inserted in written if inserted)
    return WriteResult(
        schemes_added, schemes_changed, navs_added, len(written) - navs_added, 0, moves
    )
