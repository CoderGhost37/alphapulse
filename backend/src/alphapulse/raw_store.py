"""Keeps raw downloads on disk by content hash and records each in `raw_artifact`.

A file lives at `<root>/<sha256[:2]>/<sha256>`. Storing the same content twice writes nothing
new, so a refetch of an unchanged file costs one hash.
"""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from alphapulse.models import RawArtifact
from alphapulse.models.enums import Source

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class StoredArtifact:
    id: int
    sha256: str
    # False when the same request had already returned identical content.
    new: bool


class RawStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, sha256: str) -> Path:
        return self.root / sha256[:2] / sha256

    def read(self, sha256: str) -> bytes:
        return self.path(sha256).read_bytes()

    def put(
        self,
        session: Session,
        *,
        source: Source,
        name: str,
        content: bytes,
        content_type: str,
        fetched_at: datetime,
    ) -> StoredArtifact:
        """Store `content` and record it. The caller redacts secrets first, if it has any.

        The file is written before the row, through a rename, so a row never points at a
        missing or half-written file. A file whose row was rolled back stays on disk and is
        reused by the next store of the same content.
        """
        sha256 = hashlib.sha256(content).hexdigest()
        path = self.path(sha256)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as partial:
                partial.write(content)
            os.replace(partial.name, path)
        inserted = session.execute(
            insert(RawArtifact)
            .values(
                source=source,
                name=name,
                sha256=sha256,
                fetched_at=fetched_at,
                content_type=content_type,
                size_bytes=len(content),
            )
            .on_conflict_do_nothing()
            .returning(RawArtifact.id)
        ).scalar_one_or_none()
        if inserted is not None:
            return StoredArtifact(inserted, sha256, new=True)
        existing = session.scalars(
            select(RawArtifact.id).where(
                RawArtifact.source == source,
                RawArtifact.name == name,
                RawArtifact.sha256 == sha256,
            )
        ).one()
        return StoredArtifact(existing, sha256, new=False)
