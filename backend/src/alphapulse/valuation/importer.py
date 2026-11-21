"""Loads an uploaded P/E, P/B and dividend yield file: the raw file to the raw store, one row
per (index, day), and an upload record with the lines refused.

Days already stored with the same values are left alone, so loading a file again, or files
whose years overlap, changes nothing twice. A day stored with other values takes the new file's
values, and the audit log keeps the old ones.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import AuditLog, IndexValuation, ValuationUpload
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.valuation.parsing import (
    NIFTY_50,
    ParsedValuations,
    ValuationFileError,
    parse_valuations,
)

ACTOR = "valuation_upload"
# Enough to show what went wrong in a file; the count says how many there were in all.
KEPT_REJECTIONS = 200


@dataclass(frozen=True)
class UploadResult:
    upload_id: int
    parsed: ParsedValuations
    added: int
    revised: int
    unchanged: int


def _lock_key(index_code: str) -> int:
    digest = hashlib.blake2b(f"alphapulse.valuation_upload:{index_code}".encode(), digest_size=8)
    return int.from_bytes(digest.digest(), "big", signed=True)


def _values(row: IndexValuation) -> dict[str, str | int | None]:
    def text(value: Decimal | None) -> str | None:
        return None if value is None else format(value.normalize(), "f")

    return {"pe": text(row.pe), "pb": text(row.pb), "div_yield": text(row.div_yield)}


def import_valuations(
    session: Session,
    store: RawStore,
    *,
    file_name: str,
    content: bytes,
    now: datetime,
    index_code: str = NIFTY_50,
) -> UploadResult:
    """Load one file in the caller's transaction. Raises `ValuationFileError` and stores
    nothing when the file has no header or no line that can be read.
    """
    index_code = index_code.strip().upper()
    parsed = parse_valuations(content, today=now.astimezone(IST).date(), index_code=index_code)
    if not parsed.rows:
        shown = "; ".join(f"line {line.line} {line.reason}" for line in parsed.rejected[:3])
        raise ValuationFileError(
            "no line could be read" + (f": {shown}" if shown else ", the file has no data lines")
        )
    session.execute(select(func.pg_advisory_xact_lock(_lock_key(index_code))))
    artifact = store.put(
        session,
        source=Source.NSE_INDICES,
        name=file_name,
        content=content,
        content_type="text/csv",
        fetched_at=now,
    )
    days = [row.day for row in parsed.rows]
    upload = ValuationUpload(
        index_code=index_code,
        raw_artifact_id=artifact.id,
        uploaded_at=now,
        first_day=min(days),
        last_day=max(days),
        added=0,
        revised=0,
        unchanged=0,
        rejected=len(parsed.rejected),
        rejected_lines=[
            {"line": line.line, "text": line.text, "reason": line.reason}
            for line in parsed.rejected[:KEPT_REJECTIONS]
        ],
    )
    session.add(upload)
    session.flush()
    stored = {
        row.day: row
        for row in session.scalars(
            select(IndexValuation).where(
                IndexValuation.index_code == index_code,
                IndexValuation.day.between(min(days), max(days)),
            )
        )
    }
    for row in parsed.rows:
        current = stored.get(row.day)
        if current is None:
            session.add(
                IndexValuation(
                    index_code=index_code,
                    day=row.day,
                    pe=row.pe,
                    pb=row.pb,
                    div_yield=row.div_yield,
                    upload_id=upload.id,
                    updated_at=now,
                )
            )
            upload.added += 1
            continue
        if (current.pe, current.pb, current.div_yield) == (row.pe, row.pb, row.div_yield):
            upload.unchanged += 1
            continue
        before = _values(current) | {"upload_id": current.upload_id}
        current.pe, current.pb, current.div_yield = row.pe, row.pb, row.div_yield
        current.upload_id = upload.id
        current.updated_at = now
        session.add(
            AuditLog(
                occurred_at=now,
                actor=ACTOR,
                action="valuation_revise",
                entity_type="index_valuation",
                entity_id=f"{index_code}:{row.day.isoformat()}",
                before=before,
                after=_values(current) | {"upload_id": upload.id},
            )
        )
        upload.revised += 1
    session.flush()
    return UploadResult(upload.id, parsed, upload.added, upload.revised, upload.unchanged)
