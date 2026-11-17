"""What a stored file says about its series: its publication date once, and an edition for a
series only when the file differs from the one the series' latest edition came from.
"""

from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.macro.parse import SeriesNote
from alphapulse.macro.store import record_edition
from alphapulse.models import MacroPublication, MacroSeries, MacroSeriesEdition
from alphapulse.models.enums import MacroFrequency, Source
from alphapulse.raw_store import RawStore

GOLD = SeriesSpec(Source.WORLD_BANK, "pink:test_gold", "Gold", "US$", MacroFrequency.MONTHLY, "WLD")
SILVER = SeriesSpec(
    Source.WORLD_BANK, "pink:test_silver", "Silver", "US$", MacroFrequency.MONTHLY, "WLD"
)
FIRST_RUN = datetime(2026, 11, 18, 8, 0, tzinfo=IST)


def stored(session: Session, root: Path, content: bytes) -> int:
    return (
        RawStore(root)
        .put(
            session,
            source=Source.WORLD_BANK,
            name="https://thedocs.worldbank.org/test/CMO-Historical-Data-Monthly.xlsx",
            content=content,
            content_type="application/octet-stream",
            fetched_at=FIRST_RUN,
        )
        .id
    )


def record(session: Session, artifact_id: int, run: int, *specs: SeriesSpec) -> int:
    return record_edition(
        session,
        artifact_id=artifact_id,
        known_from=FIRST_RUN + timedelta(days=run),
        published_on=date(2026, 11, 3),
        notes=[
            (spec, SeriesNote(f"{spec.name} in {artifact_id}", "The World Bank")) for spec in specs
        ],
    )


def editions(session: Session, spec: SeriesSpec) -> list[tuple[int, int, str]]:
    """Each edition as (days after the first run, file, definition), oldest first."""
    rows = session.execute(
        select(MacroSeriesEdition)
        .join(MacroSeries)
        .where(MacroSeries.code == spec.code)
        .order_by(MacroSeriesEdition.known_from)
    ).scalars()
    return [
        ((row.known_from - FIRST_RUN).days, row.raw_artifact_id, row.definition) for row in rows
    ]


def test_a_file_is_published_once_and_rereading_it_adds_nothing(
    session: Session, tmp_path: Path
) -> None:
    file = stored(session, tmp_path, b"A")

    assert record(session, file, 0, GOLD, SILVER) == 2
    assert record(session, file, 1, GOLD, SILVER) == 0

    assert editions(session, GOLD) == [(0, file, f"Gold in {file}")]
    assert editions(session, SILVER) == [(0, file, f"Silver in {file}")]
    (publication,) = session.scalars(select(MacroPublication))
    assert (publication.raw_artifact_id, publication.published_on) == (file, date(2026, 11, 3))


def test_a_file_that_comes_back_after_another_is_captured_again(
    session: Session, tmp_path: Path
) -> None:
    first, second = stored(session, tmp_path, b"A"), stored(session, tmp_path, b"B")

    counts = [
        record(session, first, 0, GOLD),
        record(session, second, 1, GOLD),
        record(session, first, 2, GOLD),
    ]

    assert counts == [1, 1, 1]
    assert [(day, file) for day, file, _ in editions(session, GOLD)] == [
        (0, first),
        (1, second),
        (2, first),
    ]
    assert len(session.scalars(select(MacroPublication)).all()) == 2


def test_a_series_gains_its_first_edition_from_a_file_the_others_already_have(
    session: Session, tmp_path: Path
) -> None:
    file = stored(session, tmp_path, b"A")
    record(session, file, 0, GOLD)

    assert record(session, file, 1, GOLD, SILVER) == 1
    assert [day for day, _, _ in editions(session, GOLD)] == [0]
    assert [day for day, _, _ in editions(session, SILVER)] == [1]
