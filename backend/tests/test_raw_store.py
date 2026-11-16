import hashlib
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.models import RawArtifact
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore, StoredArtifact

FETCHED_AT = datetime(2026, 11, 16, 10, 0, tzinfo=UTC)


def put(store: RawStore, session: Session, content: bytes) -> StoredArtifact:
    return store.put(
        session,
        source=Source.AMFI,
        name="NAVAll.txt",
        content=content,
        content_type="text/plain",
        fetched_at=FETCHED_AT,
    )


def test_content_is_stored_under_its_hash_and_recorded(session: Session, tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    stored = put(store, session, b"Scheme Code;\r\n")

    sha256 = hashlib.sha256(b"Scheme Code;\r\n").hexdigest()
    assert (stored.sha256, stored.new) == (sha256, True)
    assert (tmp_path / sha256[:2] / sha256).read_bytes() == b"Scheme Code;\r\n"
    assert store.read(sha256) == b"Scheme Code;\r\n"
    row = session.get_one(RawArtifact, stored.id)
    assert (row.source, row.name, row.size_bytes, row.fetched_at) == (
        Source.AMFI,
        "NAVAll.txt",
        14,
        FETCHED_AT,
    )


def test_storing_identical_content_again_adds_nothing(session: Session, tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    first = put(store, session, b"same")
    again = put(store, session, b"same")
    changed = put(store, session, b"changed")

    assert (again.id, again.new) == (first.id, False)
    assert changed.new
    assert session.scalar(select(func.count()).select_from(RawArtifact)) == 2
    assert len([path for path in tmp_path.rglob("*") if path.is_file()]) == 2
