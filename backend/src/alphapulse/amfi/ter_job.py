"""The `amfi_ter` job: fetch AMFI's TER workbook for each month not yet stored complete, keep
every file, store each line's TER for the month, and link lines to stored schemes through the
scheme master.

A month is complete once fetched after it ended. Until then each run fetches it again: a later
TER date advances the month's row, and a changed value for the same date is a revision, kept in
the audit log with what it replaced.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx2
from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from alphapulse.amfi.http import amfi_client
from alphapulse.amfi.ter import (
    Component,
    MasterGroup,
    ParsedTer,
    TerFormatError,
    TerRow,
    TerValues,
    fetch_master,
    fetch_ter,
    month_rows,
    parse_master,
    parse_ter,
)
from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.models import AmfiTer, AmfiTerFile, AmfiTerLine, AmfiTerLink, AuditLog, Scheme
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings

ACTOR = "amfi_ter"
log = logging.getLogger(__name__)


def add_months(month: date, count: int) -> date:
    index = month.year * 12 + month.month - 1 + count
    return date(index // 12, index % 12 + 1, 1)


def months_to_fetch(session: Session, today: date, months_back: int) -> list[date]:
    """Oldest first: this month and the `months_back` before it, less those stored complete."""
    current = today.replace(day=1)
    complete = set(session.scalars(select(AmfiTerFile.month).where(AmfiTerFile.complete)))
    wanted = (add_months(current, -back) for back in range(months_back, -1, -1))
    return [month for month in wanted if month not in complete]


@dataclass(frozen=True)
class Master:
    groups: Mapping[str, MasterGroup]
    artifact_id: int
    # Stored scheme ids by AMFI code.
    scheme_ids: Mapping[int, int]


def _unmatched_reason(master: Master, key: str) -> str | None:
    group = master.groups.get(key)
    if group is None:
        return "not_in_scheme_master"
    if len(group.amcs) > 1:
        return "name_under_several_amcs"
    if not any(code in master.scheme_ids for code in group.codes):
        return "no_stored_scheme"
    return None


def _stored_values(ter: AmfiTer) -> TerValues:
    return TerValues(
        ter.regular_base,
        ter.regular_total,
        ter.direct_base,
        ter.direct_total,
        tuple(Component(c["plan"], c["label"], Decimal(c["value"])) for c in ter.components),
    )


def _components(components: tuple[Component, ...]) -> list[dict[str, str]]:
    return [{"plan": c.plan, "label": c.label, "value": str(c.value)} for c in components]


def _audit_values(values: TerValues) -> dict[str, Any]:
    return {
        "regular_base": str(values.regular_base),
        "regular_total": str(values.regular_total),
        "direct_base": str(values.direct_base),
        "direct_total": str(values.direct_total),
        "components": _components(values.components),
    }


def _columns(row: TerRow) -> dict[str, Any]:
    return {
        "ter_date": row.ter_date,
        "regular_base": row.regular_base,
        "regular_total": row.regular_total,
        "direct_base": row.direct_base,
        "direct_total": row.direct_total,
        "components": _components(row.components),
    }


def _lines(session: Session, rows: Mapping[tuple[str, str], TerRow]) -> dict[tuple[str, str], int]:
    """Line ids by (NSDL code, name key), adding new lines and refreshing their descriptions."""
    stored = {
        (line.nsdl_code, line.name_key): line
        for line in session.scalars(
            select(AmfiTerLine).where(AmfiTerLine.name_key.in_({key for _, key in rows}))
        )
    }
    for line, row in rows.items():
        found = stored.get(line)
        if found is None:
            found = AmfiTerLine(
                nsdl_code=row.nsdl_code,
                name=row.name,
                name_key=line[1],
                scheme_type=row.scheme_type,
                category=row.category,
            )
            session.add(found)
            stored[line] = found
        else:
            found.name, found.scheme_type, found.category = (
                row.name,
                row.scheme_type,
                row.category,
            )
    session.flush()
    return {line: stored[line].id for line in rows}


def store_month(
    session: Session,
    *,
    month: date,
    parsed: ParsedTer,
    master: Master,
    artifact_id: int,
    run_id: int,
    now: datetime,
) -> tuple[AmfiTerFile, int]:
    """Store one month's file. Returns its record and the rows it added or changed."""
    chosen = month_rows(parsed.rows)
    problems = Counter(parsed.problems)
    if chosen.conflicting:
        problems["conflicting_lines"] = len(chosen.conflicting)
    line_ids = _lines(session, chosen.rows)

    unmatched: list[dict[str, str]] = []
    links: list[dict[str, Any]] = []
    for line, row in sorted(chosen.rows.items()):
        reason = _unmatched_reason(master, line[1])
        if reason is not None:
            unmatched.append({"nsdl_code": row.nsdl_code, "name": row.name, "reason": reason})
            continue
        for code in sorted(master.groups[line[1]].codes):
            if (scheme_id := master.scheme_ids.get(code)) is not None:
                links.append(
                    {
                        "line_id": line_ids[line],
                        "scheme_id": scheme_id,
                        "linked_at": now,
                        "master_artifact_id": master.artifact_id,
                    }
                )
    links_added = 0
    if links:
        result = session.execute(
            pg_insert(AmfiTerLink).on_conflict_do_nothing().returning(AmfiTerLink.line_id), links
        )
        links_added = len(result.all())

    stored = {
        ter.line_id: ter
        for ter in session.scalars(
            select(AmfiTer).where(AmfiTer.month == month, AmfiTer.line_id.in_(line_ids.values()))
        )
    }
    changes: Counter[str] = Counter()
    audits: list[dict[str, Any]] = []
    for line, row in chosen.rows.items():
        line_id = line_ids[line]
        ter = stored.get(line_id)
        if ter is None:
            session.add(
                AmfiTer(line_id=line_id, month=month, raw_artifact_id=artifact_id, **_columns(row))
            )
            changes["added"] += 1
        elif row.ter_date < ter.ter_date:
            changes["older"] += 1
        elif row.ter_date == ter.ter_date and row.values() == _stored_values(ter):
            changes["unchanged"] += 1
        else:
            if row.ter_date == ter.ter_date:
                changes["revised"] += 1
                audits.append(
                    {
                        "occurred_at": now,
                        "actor": ACTOR,
                        "action": "ter_revised",
                        "entity_type": "amfi_ter",
                        "entity_id": f"{row.nsdl_code}:{month.isoformat()}",
                        "before": {
                            "ter_date": ter.ter_date.isoformat(),
                            **_audit_values(_stored_values(ter)),
                            "raw_artifact_id": ter.raw_artifact_id,
                        },
                        "after": {
                            "ter_date": row.ter_date.isoformat(),
                            **_audit_values(row.values()),
                            "raw_artifact_id": artifact_id,
                        },
                    }
                )
            else:
                changes["advanced"] += 1
            for column, value in _columns(row).items():
                setattr(ter, column, value)
            ter.raw_artifact_id = artifact_id
    if audits:
        session.execute(insert(AuditLog), audits)

    complete = now.astimezone(IST).date() >= add_months(month, 1)
    record = AmfiTerFile(
        job_run_id=run_id,
        month=month,
        fetched_at=now,
        raw_artifact_id=artifact_id,
        master_artifact_id=master.artifact_id,
        complete=complete,
        data_rows=parsed.data_rows,
        last_ter_date=max((row.ter_date for row in parsed.rows), default=None),
        lines=len(chosen.rows),
        matched_lines=len(chosen.rows) - len(unmatched),
        unmatched_lines=len(unmatched),
        problems=dict(problems),
        changes={
            kind: changes[kind] for kind in ("added", "advanced", "revised", "unchanged", "older")
        },
        unmatched=unmatched,
    )
    session.add(record)
    if unmatched:
        log.warning(
            "TER lines matched no stored scheme",
            extra={
                "month": month.isoformat(),
                "unmatched": len(unmatched),
                "lines": [f"{item['nsdl_code']} {item['name']}" for item in unmatched],
            },
        )
    changed = changes["added"] + changes["advanced"] + changes["revised"] + links_added
    return record, changed


def ingest_ter(
    context: JobContext,
    client: httpx2.Client,
    store: RawStore,
    *,
    months_back: int,
    delay_seconds: float,
    sleep: Callable[[float], None],
) -> int:
    now = context.started_at
    with Session(context.engine) as session:
        months = months_to_fetch(session, now.astimezone(IST).date(), months_back)
    if not months:
        return 0

    fetched = fetch_master(client)
    with Session(context.engine) as session:
        artifact = store.put(
            session,
            source=Source.AMFI,
            name=fetched.url,
            content=fetched.content,
            content_type=fetched.content_type,
            fetched_at=now,
        )
        session.commit()
    try:
        groups = parse_master(fetched.content)
    except TerFormatError as error:
        raise ValueError(f"{error} The file is at {store.path(artifact.sha256)}.") from error

    with Session(context.engine) as session:
        codes = session.execute(select(Scheme.amfi_code, Scheme.id))
        scheme_ids = {code: scheme_id for code, scheme_id in codes}
    master = Master(groups, artifact.id, scheme_ids)
    changed = 0
    for month in months:
        sleep(delay_seconds)
        download = fetch_ter(client, month)
        with Session(context.engine) as session:
            stored = store.put(
                session,
                source=Source.AMFI,
                name=download.url,
                content=download.content,
                content_type=download.content_type,
                fetched_at=now,
            )
            try:
                parsed = parse_ter(download.content, month)
            except TerFormatError as error:
                raise ValueError(f"{error} The file is at {store.path(stored.sha256)}.") from error
            _, rows = store_month(
                session,
                month=month,
                parsed=parsed,
                master=master,
                artifact_id=stored.id,
                run_id=context.run_id,
                now=now,
            )
            session.commit()
        changed += rows
    return changed


def amfi_ter(context: JobContext) -> int:
    settings = Settings()
    if not settings.amfi_ter_enabled:
        log.info("amfi_ter is off until AMFI_TER_ENABLED is set; see PROGRESS, Needs Kushagra")
        return 0
    with amfi_client() as client:
        return ingest_ter(
            context,
            client,
            RawStore(settings.raw_data_dir),
            months_back=settings.amfi_ter_months,
            delay_seconds=settings.amfi_ter_delay_seconds,
            sleep=time.sleep,
        )
