from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

import alphapulse.models  # noqa: F401  (registers every table on Base.metadata)
from alphapulse.db import Base, database_url
from alphapulse.macro.catalogue import SeriesSpec
from alphapulse.macro.store import upsert_series
from alphapulse.models.enums import MacroFrequency, Source
from alphapulse.settings import Settings

# The revision a test leaves the database at after a refused downgrade.
HEAD = "0055"

CATALOG = text(
    """
    SELECT 'column', table_name || '.' || column_name,
           concat_ws(' ', data_type, character_maximum_length, numeric_precision, numeric_scale,
                     is_nullable, column_default)
    FROM information_schema.columns WHERE table_schema = :schema
    UNION ALL
    SELECT 'constraint', cls.relname || '.' || con.conname, pg_get_constraintdef(con.oid)
    FROM pg_constraint con
    JOIN pg_class cls ON cls.oid = con.conrelid
    JOIN pg_namespace ns ON ns.oid = cls.relnamespace
    WHERE ns.nspname = :schema
    UNION ALL
    SELECT 'index', tablename || '.' || indexname, indexdef
    FROM pg_indexes WHERE schemaname = :schema
    """
)


def catalog(connection: Connection, schema: str) -> set[tuple[str, str, str]]:
    rows = connection.execute(CATALOG, {"schema": schema})
    return {
        (kind, name, definition.replace(f"{schema}.", ""))
        for kind, name, definition in rows
        if not name.startswith("alembic_version.")
    }


def test_migrations_round_trip_and_match_models(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    command.check(alembic_config)


def test_migrations_build_the_same_columns_constraints_and_indexes_as_the_models(
    engine: Engine,
) -> None:
    # Autogenerate ignores CHECK constraints, so compare the catalogs directly.
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS models CASCADE; CREATE SCHEMA models"))
        Base.metadata.create_all(
            connection.execution_options(schema_translate_map={None: "models"})
        )
    try:
        with engine.connect() as connection:
            from_models = catalog(connection, "models")
            from_migrations = catalog(connection, "public")
        assert from_models
        assert from_migrations == from_models
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA models CASCADE"))


def test_password_file_overrides_url_password(tmp_path: Path) -> None:
    password_file = tmp_path / "db_password"
    password_file.write_text("from-file\n")
    settings = Settings(
        database_url="postgresql://alphapulse@postgres:5432/alphapulse",
        database_password_file=password_file,
    )
    url = database_url(settings)
    assert url.password == "from-file"
    assert url.drivername == "postgresql+psycopg"


INSERT_SERIES = text(
    "INSERT INTO macro_series (source, code, name, unit, frequency, geography) "
    "VALUES ('fred', :code, 'A series', '%', :frequency, 'USA')"
)


def macro_series_shape(engine: Engine) -> tuple[str, int, bool]:
    """The revision, the frequency column's length and whether `year_start_month` exists."""
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        lengths: dict[str, int | None] = dict(
            connection.execute(
                text(
                    "SELECT column_name, character_maximum_length FROM information_schema.columns "
                    "WHERE table_name = 'macro_series'"
                )
            ).all()
        )
    return str(version), int(lengths["frequency"] or 0), "year_start_month" in lengths


@pytest.fixture
def at_head(alembic_config: Config, clean_ops: Engine) -> Iterator[Engine]:
    """For tests that move between revisions: leaves the database at head and empty."""
    try:
        yield clean_ops
    finally:
        command.upgrade(alembic_config, "head")


def test_0011_keeps_existing_series_calendar_and_stores_fiscal_quarters(
    alembic_config: Config, at_head: Engine
) -> None:
    command.downgrade(alembic_config, "0010")
    with at_head.begin() as connection:
        connection.execute(INSERT_SERIES, {"code": "DGS10", "frequency": "monthly"})

    command.upgrade(alembic_config, "head")

    with at_head.connect() as connection:
        existing = connection.execute(
            text("SELECT frequency, year_start_month FROM macro_series WHERE code = 'DGS10'")
        ).one()
    assert tuple(existing) == ("monthly", 1)
    quarterly = SeriesSpec(
        source=Source.MOSPI,
        code="nas:test:quarterly",
        name="A fiscal quarterly series",
        unit="₹ crore",
        frequency=MacroFrequency.QUARTERLY,
        geography="IND",
        year_start_month=4,
    )
    with Session(at_head) as session:
        upsert_series(session, quarterly)
        session.commit()
    with at_head.connect() as connection:
        stored = connection.execute(
            text("SELECT frequency, year_start_month FROM macro_series WHERE code = :code"),
            {"code": quarterly.code},
        ).one()
    assert tuple(stored) == ("quarterly", 4)


@pytest.mark.parametrize("month", [0, 13])
def test_a_year_start_outside_the_calendar_is_refused(at_head: Engine, month: int) -> None:
    with (
        pytest.raises(IntegrityError, match="year_start_month_is_a_month"),
        at_head.begin() as connection,
    ):
        connection.execute(
            text(
                "INSERT INTO macro_series "
                "(source, code, name, unit, frequency, geography, year_start_month) "
                "VALUES ('fred', 'X', 'X', '%', 'monthly', 'USA', :month)"
            ),
            {"month": month},
        )


@pytest.mark.parametrize(
    ("frequency", "year_start_month"),
    [("quarterly", 1), ("monthly", 4)],
    ids=["quarterly", "april-year"],
)
def test_0011_downgrade_refuses_series_the_older_schema_cannot_hold(
    alembic_config: Config, at_head: Engine, frequency: str, year_start_month: int
) -> None:
    with at_head.begin() as connection:
        connection.execute(INSERT_SERIES, {"code": "HELD", "frequency": frequency})
        connection.execute(
            text("UPDATE macro_series SET year_start_month = :month WHERE code = 'HELD'"),
            {"month": year_start_month},
        )

    with pytest.raises(RuntimeError, match="1 macro series are quarterly or have a year"):
        command.downgrade(alembic_config, "0010")

    assert macro_series_shape(at_head) == (HEAD, 9, True)
    with at_head.connect() as connection:
        held = connection.execute(
            text("SELECT frequency, year_start_month FROM macro_series WHERE code = 'HELD'")
        ).one()
    assert tuple(held) == (frequency, year_start_month)


def test_0011_downgrades_and_upgrades_an_empty_table(
    alembic_config: Config, at_head: Engine
) -> None:
    command.downgrade(alembic_config, "0010")
    assert macro_series_shape(at_head) == ("0010", 7, False)

    command.upgrade(alembic_config, "0011")
    assert macro_series_shape(at_head) == ("0011", 9, True)


def edition_tables(engine: Engine) -> tuple[str, set[str]]:
    """The revision, and which of the two edition tables exist."""
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        tables = connection.scalars(
            text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                "AND table_name IN ('macro_publication', 'macro_series_edition')"
            )
        )
        return str(version), set(tables)


def hold_a_publication(engine: Engine, with_edition: bool) -> None:
    with engine.begin() as connection:
        connection.execute(INSERT_SERIES, {"code": "pink:held", "frequency": "monthly"})
        connection.execute(
            text(
                "INSERT INTO raw_artifact (source, name, sha256, fetched_at, content_type, "
                "size_bytes) VALUES ('world_bank', 'held.xlsx', :sha, now(), 'x', 1)"
            ),
            {"sha": "0" * 64},
        )
        connection.execute(
            text(
                "INSERT INTO macro_publication (raw_artifact_id, published_on) "
                "SELECT id, DATE '2026-11-03' FROM raw_artifact"
            )
        )
        if with_edition:
            connection.execute(
                text(
                    "INSERT INTO macro_series_edition (series_id, known_from, raw_artifact_id, "
                    "definition, attribution) SELECT macro_series.id, now(), raw_artifact.id, "
                    "'held definition', 'held credit' FROM macro_series, raw_artifact"
                )
            )


@pytest.mark.parametrize(
    ("with_edition", "reason"),
    [
        (False, "0 series editions and 1 publications would be lost"),
        (True, "1 series editions and 1 publications would be lost"),
    ],
    ids=["publication", "edition"],
)
def test_0012_downgrade_refuses_while_a_file_or_edition_is_held(
    alembic_config: Config, at_head: Engine, with_edition: bool, reason: str
) -> None:
    hold_a_publication(at_head, with_edition)

    with pytest.raises(RuntimeError, match=reason):
        command.downgrade(alembic_config, "0011")

    assert edition_tables(at_head) == (HEAD, {"macro_publication", "macro_series_edition"})
    with at_head.connect() as connection:
        held = connection.execute(
            text(
                "SELECT published_on, (SELECT count(*) FROM macro_series_edition) "
                "FROM macro_publication"
            )
        ).one()
    assert (str(held[0]), held[1]) == ("2026-11-03", int(with_edition))


def test_0012_downgrades_and_upgrades_empty_tables(alembic_config: Config, at_head: Engine) -> None:
    command.downgrade(alembic_config, "0011")
    assert edition_tables(at_head) == ("0011", set())

    command.upgrade(alembic_config, "0012")
    assert edition_tables(at_head) == ("0012", {"macro_publication", "macro_series_edition"})


CAP_TABLES = {"cap_list", "cap_list_entry", "cap_list_capture"}


def cap_tables(engine: Engine) -> tuple[str, set[str]]:
    """The revision, and which of the three market-cap tables exist."""
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        tables = connection.scalars(
            text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                "AND table_name LIKE 'cap_list%'"
            )
        )
        return str(version), set(tables)


def hold_a_cap_list(engine: Engine, captured: bool) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO cap_list (sha256, period_end, entries) "
                "VALUES (:sha, DATE '2026-06-30', 1)"
            ),
            {"sha": "a" * 64},
        )
        connection.execute(
            text(
                "INSERT INTO cap_list_entry (list_id, isin, rank, company_name, category, "
                "average_crore) SELECT id, 'INE002A01018', 1, 'Held Ltd', 'large', "
                "0.00049799999999999996 FROM cap_list"
            )
        )
        if captured:
            connection.execute(
                text(
                    "INSERT INTO raw_artifact (source, name, sha256, fetched_at, content_type, "
                    "size_bytes) VALUES ('amfi', 'held.xlsx', :sha, now(), 'x', 1)"
                ),
                {"sha": "a" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO cap_list_capture (list_id, raw_artifact_id, captured_at) "
                    "SELECT cap_list.id, raw_artifact.id, now() FROM cap_list, raw_artifact"
                )
            )


@pytest.mark.parametrize(
    ("captured", "reason"),
    [
        (False, "1 market-cap lists with 1 entries and 0 captures would be lost"),
        (True, "1 market-cap lists with 1 entries and 1 captures would be lost"),
    ],
    ids=["list", "captured-list"],
)
def test_0013_downgrade_refuses_while_a_list_is_held(
    alembic_config: Config, at_head: Engine, captured: bool, reason: str
) -> None:
    hold_a_cap_list(at_head, captured)

    with pytest.raises(RuntimeError, match=reason):
        command.downgrade(alembic_config, "0012")

    assert cap_tables(at_head) == (HEAD, CAP_TABLES)
    with at_head.connect() as connection:
        held = connection.execute(
            text(
                "SELECT period_end, isin, average_crore, "
                "(SELECT count(*) FROM cap_list_capture) FROM cap_list JOIN cap_list_entry "
                "ON cap_list_entry.list_id = cap_list.id"
            )
        ).one()
    assert (str(held[0]), held[1], str(held[2]), held[3]) == (
        "2026-06-30",
        "INE002A01018",
        "0.000497999999999999960000",
        int(captured),
    )


def test_0013_downgrades_and_upgrades_empty_tables(alembic_config: Config, at_head: Engine) -> None:
    command.downgrade(alembic_config, "0012")
    assert cap_tables(at_head) == ("0012", set())

    command.upgrade(alembic_config, "head")
    assert cap_tables(at_head) == (HEAD, CAP_TABLES)


SOURCE_TABLES = {"source_document", "document_parse", "document_page"}


def source_tables(engine: Engine) -> tuple[str, set[str]]:
    """The revision, and which of the three Sources tables exist."""
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        tables = connection.scalars(
            text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                "AND table_name IN ('source_document', 'document_parse', 'document_page')"
            )
        )
        return str(version), set(tables)


def hold_a_document(engine: Engine, parsed: bool) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO raw_artifact (source, name, sha256, fetched_at, content_type, "
                "size_bytes) VALUES ('manual', 'held.pdf', :sha, now(), 'application/pdf', 1)"
            ),
            {"sha": "b" * 64},
        )
        connection.execute(
            text(
                "INSERT INTO source_document (sha256, raw_artifact_id, publisher, title, "
                "uploaded_at) SELECT :sha, id, 'Held publisher', 'Held title', now() "
                "FROM raw_artifact"
            ),
            {"sha": "b" * 64},
        )
        if parsed:
            connection.execute(
                text(
                    "INSERT INTO document_parse (document_id, parser, parsed_at) "
                    "SELECT id, 'pdf-text/1; held', now() FROM source_document"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO document_page (parse_id, page_number, text) "
                    "SELECT id, 1, E'Held\\r\\npage' FROM document_parse"
                )
            )


@pytest.mark.parametrize(
    ("parsed", "reason"),
    [
        (False, "1 source documents with 0 parses and 0 pages would be lost"),
        (True, "1 source documents with 1 parses and 1 pages would be lost"),
    ],
    ids=["document", "parsed-document"],
)
def test_0014_downgrade_refuses_while_a_document_is_held(
    alembic_config: Config, at_head: Engine, parsed: bool, reason: str
) -> None:
    hold_a_document(at_head, parsed)

    with pytest.raises(RuntimeError, match=reason):
        command.downgrade(alembic_config, "0013")

    assert source_tables(at_head) == (HEAD, SOURCE_TABLES)
    with at_head.connect() as connection:
        held = connection.execute(
            text(
                "SELECT title, (SELECT string_agg(text, '') FROM document_page) "
                "FROM source_document"
            )
        ).one()
    assert tuple(held) == ("Held title", "Held\r\npage" if parsed else None)


def test_0014_downgrades_and_upgrades_empty_tables(alembic_config: Config, at_head: Engine) -> None:
    command.downgrade(alembic_config, "0013")
    assert source_tables(at_head) == ("0013", set())

    command.upgrade(alembic_config, "head")
    assert source_tables(at_head) == (HEAD, SOURCE_TABLES)


THEME_TABLES = {"theme", "theme_evidence"}


def theme_tables(engine: Engine) -> tuple[str, set[str]]:
    """The revision, and which of the two theme tables exist."""
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        tables = connection.scalars(
            text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
                "AND table_name IN ('theme', 'theme_evidence')"
            )
        )
        return str(version), set(tables)


def test_0015_downgrade_refuses_while_a_theme_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    hold_a_document(at_head, parsed=True)
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO theme (title, geography, driver, direction, horizon, stage, "
                "strength, review_by, status, created_at, reviewed_at) VALUES ('Held theme', "
                "'global', 'commodity', 'down', 'under_6_months', 'emerging', 1, "
                "'2027-02-18', 'active', now(), now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO theme_evidence (theme_id, parse_id, page_number, quote, policy, "
                "match_start, match_end, added_at) SELECT theme.id, document_parse.id, 1, "
                "'Held', 'quote-check/1', 0, 4, now() FROM theme, document_parse"
            )
        )

    with pytest.raises(RuntimeError, match="1 themes with 1 pieces of evidence would be lost"):
        command.downgrade(alembic_config, "0014")

    assert theme_tables(at_head) == (HEAD, THEME_TABLES)


def test_0016_downgrade_refuses_while_an_exposure_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sector (code, name, nse_industry, sort_order) "
                "VALUES ('power', 'Power', 'Power', 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO theme (title, geography, driver, direction, horizon, stage, "
                "strength, review_by, status, created_at, reviewed_at) VALUES ('Held theme', "
                "'india', 'fiscal', 'up', 'over_18_months', 'underway', 2, "
                "'2027-02-18', 'active', now(), now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO theme_sector_exposure (theme_id, sector_code, exposure, reason, "
                "updated_at) SELECT id, 'power', 2, 'Held reason', now() FROM theme"
            )
        )

    with pytest.raises(RuntimeError, match="1 theme sector exposures would be lost"):
        command.downgrade(alembic_config, "0015")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT reason FROM theme_sector_exposure"))
    assert (version, held) == (HEAD, "Held reason")


def test_0015_downgrades_and_upgrades_empty_tables(alembic_config: Config, at_head: Engine) -> None:
    command.downgrade(alembic_config, "0014")
    assert theme_tables(at_head) == ("0014", set())

    command.upgrade(alembic_config, "head")
    assert theme_tables(at_head) == (HEAD, THEME_TABLES)


def test_0017_downgrade_refuses_while_a_run_or_a_mark_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    hold_a_document(at_head, parsed=True)
    with at_head.begin() as connection:
        connection.execute(text("UPDATE source_document SET may_send = true"))

    with pytest.raises(RuntimeError, match="0 extraction runs and 1 documents marked"):
        command.downgrade(alembic_config, "0016")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == HEAD


def test_0018_downgrade_refuses_while_a_sector_has_an_activity_series(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sector (code, name, nse_industry, sort_order) "
                "VALUES ('power', 'Power', 'Power', 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO macro_series (source, code, name, unit, frequency, geography) "
                "VALUES ('mospi', 'iip:x:index', 'IIP', 'index', 'monthly', 'IND')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sector_activity_series (sector_code, series_id, reason, updated_at) "
                "SELECT 'power', id, 'Held reason', now() FROM macro_series"
            )
        )

    with pytest.raises(RuntimeError, match="1 sector activity series choices would be lost"):
        command.downgrade(alembic_config, "0017")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT reason FROM sector_activity_series"))
    assert (version, held) == (HEAD, "Held reason")

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM sector_activity_series"))
    command.downgrade(alembic_config, "0017")
    command.upgrade(alembic_config, "head")


def test_0019_downgrade_refuses_while_a_research_run_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO research_run (taken_at, method, fingerprint) "
                "VALUES (now(), 'sector-z/1', repeat('a', 64))"
            )
        )

    with pytest.raises(RuntimeError, match="1 research runs would be lost"):
        command.downgrade(alembic_config, "0018")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT count(*) FROM research_run"))
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM research_run"))
    command.downgrade(alembic_config, "0018")
    command.upgrade(alembic_config, "head")


def test_0022_downgrade_refuses_while_a_fundamental_snapshot_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO instrument (isin, name, asset_class) "
                "VALUES ('INE002A01018', 'Reliance', 'equity')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO raw_artifact (source, name, sha256, content_type, size_bytes, "
                "fetched_at) VALUES ('upstox', 'held', repeat('a', 64), 'application/json', 2, "
                "now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO fundamental_snapshot (instrument_id, statement, basis, "
                "period_kind, period_month, line, known_from, value, raw_artifact_id) "
                "SELECT i.id, 'income', 'consolidated', 'quarterly', '2026-09-01', 'revenue', "
                "now(), 336394, a.id FROM instrument i, raw_artifact a"
            )
        )

    with pytest.raises(RuntimeError, match="1 fundamental snapshots would be lost"):
        command.downgrade(alembic_config, "0021")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT value FROM fundamental_snapshot"))
    assert (version, held) == (HEAD, 336394)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM fundamental_snapshot"))
    command.downgrade(alembic_config, "0021")
    command.upgrade(alembic_config, "head")


def test_0023_says_a_run_taken_before_it_has_no_stage(
    alembic_config: Config, at_head: Engine
) -> None:
    command.downgrade(alembic_config, "0022")
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sector (code, name, nse_industry, sort_order) "
                "VALUES ('banks', 'Banks', 'Financial Services', 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO research_run (id, taken_at, method, fingerprint) "
                "VALUES (1, now(), 'sector-z/1', repeat('a', 64))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sector_score (run_id, sector_code, composite, weight_used, "
                "factors_used) VALUES (1, 'banks', NULL, 0, 0)"
            )
        )

    command.upgrade(alembic_config, "head")

    with at_head.connect() as connection:
        found = connection.execute(
            text("SELECT stage, stage_detail, stage_week, early FROM sector_score")
        ).one()
    assert tuple(found) == (None, "This run was taken before stages were built.", None, False)


def test_0024_downgrade_refuses_while_a_factor_scored_per_sector_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO research_run (id, taken_at, method, fingerprint) "
                "VALUES (1, now(), 'sector-z/1', repeat('a', 64))"
            )
        )
        connection.execute(
            text(
                "INSERT INTO research_run_factor (run_id, factor, weight, status, z_kind, "
                "scale_rule, values_count) "
                "VALUES (1, 'valuation', 1, 'scored', 'own_history', 'per_sector', 3)"
            )
        )

    with pytest.raises(RuntimeError, match="1 research run factors were scored against"):
        command.downgrade(alembic_config, "0023")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT scale_rule FROM research_run_factor"))
    assert (version, held) == (HEAD, "per_sector")

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM research_run_factor"))
    command.downgrade(alembic_config, "0023")
    command.upgrade(alembic_config, "head")


HELD_INSTRUMENT_AND_ARTIFACT = (
    "INSERT INTO instrument (isin, name, asset_class) VALUES ('INE002A01018', 'Reliance', "
    "'equity')",
    "INSERT INTO raw_artifact (source, name, sha256, content_type, size_bytes, fetched_at) "
    "VALUES ('upstox', 'held', repeat('a', 64), 'application/json', 2, now())",
)
HELD_BY_0025 = {
    "fundamental snapshots of a balance sheet": (
        "fundamental_snapshot",
        "INSERT INTO fundamental_snapshot (instrument_id, statement, basis, period_kind, "
        "period_month, line, known_from, value, raw_artifact_id) SELECT i.id, 'balance_sheet', "
        "'consolidated', 'yearly', '2026-03-01', 'total_assets', now(), 2178140, a.id "
        "FROM instrument i, raw_artifact a",
    ),
    "per-share snapshots": (
        "per_share_snapshot",
        "INSERT INTO per_share_snapshot (instrument_id, basis, period_month, line, known_from, "
        "rupees, raw_artifact_id) SELECT i.id, 'consolidated', '2026-03-01', 'eps_basic', now(), "
        "59.69, a.id FROM instrument i, raw_artifact a",
    ),
    "shareholding snapshots": (
        "shareholding_snapshot",
        "INSERT INTO shareholding_snapshot (instrument_id, period_month, holder, known_from, "
        "percent, raw_artifact_id) SELECT i.id, '2026-09-01', 'promoters', now(), 50.44, a.id "
        "FROM instrument i, raw_artifact a",
    ),
}


def test_0025_keeps_each_stored_income_line_as_an_income_statement_line(
    alembic_config: Config, at_head: Engine
) -> None:
    command.downgrade(alembic_config, "0024")
    with at_head.begin() as connection:
        for statement in HELD_INSTRUMENT_AND_ARTIFACT:
            connection.execute(text(statement))
        connection.execute(
            text(
                "INSERT INTO fundamental_snapshot (instrument_id, basis, period_kind, "
                "period_month, line, known_from, value, raw_artifact_id) "
                "SELECT i.id, 'consolidated', 'yearly', '2026-03-01', 'net_profit', now(), "
                "95610, a.id FROM instrument i, raw_artifact a"
            )
        )
    command.upgrade(alembic_config, "head")

    with at_head.connect() as connection:
        held = connection.execute(
            text("SELECT statement, line, value FROM fundamental_snapshot")
        ).one()
    assert tuple(held) == ("income", "net_profit", 95610)


@pytest.mark.parametrize("what", HELD_BY_0025)
def test_0025_downgrade_refuses_while_a_row_it_can_hold_is_held(
    alembic_config: Config, at_head: Engine, what: str
) -> None:
    table, insert_row = HELD_BY_0025[what]
    with at_head.begin() as connection:
        for statement in (*HELD_INSTRUMENT_AND_ARTIFACT, insert_row):
            connection.execute(text(statement))

    with pytest.raises(RuntimeError, match=f"1 {what}.* would be lost"):
        command.downgrade(alembic_config, "0024")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608
    command.downgrade(alembic_config, "0024")
    command.upgrade(alembic_config, "head")


def test_0026_downgrade_refuses_while_an_auditor_concern_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
        connection.execute(
            text(
                "INSERT INTO auditor_concern (instrument_id, reason, set_at) "
                "SELECT id, 'Qualified opinion.', now() FROM instrument"
            )
        )

    with pytest.raises(RuntimeError, match="1 auditor concerns would be lost"):
        command.downgrade(alembic_config, "0025")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT count(*) FROM auditor_concern"))
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM auditor_concern"))
    command.downgrade(alembic_config, "0025")
    command.upgrade(alembic_config, "head")


def test_0028_downgrade_refuses_while_a_listed_action_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        for statement in HELD_INSTRUMENT_AND_ARTIFACT:
            connection.execute(text(statement))
        connection.execute(
            text(
                "INSERT INTO listed_action_snapshot (instrument_id, kind, ex_date, announced_on, "
                "dividend_type, known_from, record_date, ratio_from, ratio_to, details, "
                "raw_artifact_id) SELECT i.id, 'bonus', '2024-10-28', '2024-09-05', '', now(), "
                "'2024-10-28', 1, 1, 'Bonus 1:1', a.id FROM instrument i, raw_artifact a"
            )
        )

    with pytest.raises(RuntimeError, match="1 listed corporate actions would be lost"):
        command.downgrade(alembic_config, "0027")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT count(*) FROM listed_action_snapshot"))
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM listed_action_snapshot"))
    command.downgrade(alembic_config, "0027")
    command.upgrade(alembic_config, "head")


@pytest.mark.parametrize("reason", ["", " padded ", "x" * 501])
def test_an_auditor_concern_needs_a_trimmed_reason_of_at_most_500_characters(
    at_head: Engine, reason: str
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
    refused = IntegrityError if len(reason) <= 500 else DataError
    with pytest.raises(refused), at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO auditor_concern (instrument_id, reason, set_at) "
                "SELECT id, :reason, now() FROM instrument"
            ),
            {"reason": reason},
        )


INSERT_CANDIDATE = text(
    "INSERT INTO candidate (instrument_id, state, started_at, changed_at, reject_reason) "
    "SELECT id, :state, now(), now(), :reason FROM instrument"
)


def test_0027_downgrade_refuses_while_a_candidate_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
        connection.execute(INSERT_CANDIDATE, {"state": "researching", "reason": None})
        connection.execute(
            text(
                "INSERT INTO thesis (instrument_id, why_company, updated_at) "
                "SELECT id, 'Cheap for its growth.', now() FROM instrument"
            )
        )

    with pytest.raises(RuntimeError, match="1 candidates and their theses would be lost"):
        command.downgrade(alembic_config, "0026")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT count(*) FROM thesis"))
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM thesis; DELETE FROM candidate"))
    command.downgrade(alembic_config, "0026")
    command.upgrade(alembic_config, "head")


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("rejected", None),
        ("researching", "Too expensive."),
        ("rejected", " padded "),
        ("rejected", ""),
        ("screened", None),
    ],
)
def test_a_candidate_has_a_trimmed_reject_reason_exactly_when_rejected(
    at_head: Engine, state: str, reason: str | None
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(INSERT_CANDIDATE, {"state": state, "reason": reason})


def test_a_thesis_field_is_trimmed_and_never_empty(at_head: Engine) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
        connection.execute(INSERT_CANDIDATE, {"state": "researching", "reason": None})
    for value in ("", " padded"):
        with pytest.raises(IntegrityError), at_head.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thesis (instrument_id, why_now, updated_at) "
                    "SELECT id, :value, now() FROM instrument"
                ),
                {"value": value},
            )


HELD_REPORT = (
    HELD_INSTRUMENT_AND_ARTIFACT[0],
    "INSERT INTO raw_artifact (source, name, sha256, fetched_at, content_type, size_bytes) "
    "VALUES ('manual', 'note.pdf', repeat('c', 64), now(), 'application/pdf', 1)",
    "INSERT INTO source_document (sha256, raw_artifact_id, publisher, title, uploaded_at) "
    "SELECT repeat('c', 64), id, 'Example Securities', 'Note', now() FROM raw_artifact",
    "INSERT INTO document_parse (document_id, parser, parsed_at) "
    "SELECT id, 'pdf-text/1; held', now() FROM source_document",
    "INSERT INTO document_page (parse_id, page_number, text) "
    "SELECT id, 1, 'Rating: BUY. EPS 45.20 Revenue 12,450' FROM document_parse",
    "INSERT INTO research_report (document_id, instrument_id, broker, report_date, rating, "
    "rating_text, entered_at, changed_at) SELECT d.id, i.id, 'Example Securities', "
    "'2026-11-18', 'buy', 'BUY', now(), now() FROM source_document d, instrument i",
)
INSERT_FIGURE = text(
    "INSERT INTO report_figure (report_id, kind, fiscal_year, metric, crore, rupees, parse_id, "
    "page_number, quote, policy, match_start, match_end) "
    "SELECT r.id, :kind, :year, :metric, :crore, :rupees, p.id, 1, 'Rating: BUY', "
    "'quote-check/1', 0, 11 FROM research_report r, document_parse p"
)
RATING_FIGURE = {"kind": "rating", "year": None, "metric": None, "crore": None, "rupees": None}


def hold_report(engine: Engine) -> None:
    with engine.begin() as connection:
        for statement in HELD_REPORT:
            connection.execute(text(statement))


def test_0029_downgrade_refuses_while_a_report_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    hold_report(at_head)
    with at_head.begin() as connection:
        connection.execute(INSERT_FIGURE, RATING_FIGURE)

    with pytest.raises(RuntimeError, match="1 research reports and their cited figures"):
        command.downgrade(alembic_config, "0028")

    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        held = connection.scalar(text("SELECT count(*) FROM report_figure"))
    assert (version, held) == (HEAD, 1)

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM report_figure; DELETE FROM research_report"))
    command.downgrade(alembic_config, "0028")
    command.upgrade(alembic_config, "head")


@pytest.mark.parametrize(
    ("kind", "year", "metric", "crore", "rupees"),
    [
        ("estimate", 2027, "eps", 45, None),
        ("estimate", 2027, "revenue", None, 12450),
        ("estimate", 2027, "revenue", 12450, 12450),
        ("estimate", None, "revenue", 12450, None),
        ("estimate", 1999, "revenue", 12450, None),
        ("rating", 2027, None, None, None),
        ("target", None, None, None, 1450),
    ],
)
def test_a_figure_holds_a_value_only_as_an_estimate_in_its_metrics_unit(
    at_head: Engine,
    kind: str,
    year: int | None,
    metric: str | None,
    crore: int | None,
    rupees: int | None,
) -> None:
    hold_report(at_head)
    figure = {"kind": kind, "year": year, "metric": metric, "crore": crore, "rupees": rupees}
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(INSERT_FIGURE, figure)


def test_a_report_has_one_figure_of_each_kind_and_year(at_head: Engine) -> None:
    hold_report(at_head)
    eps = {"kind": "estimate", "year": 2027, "metric": "eps", "crore": None, "rupees": 45}
    with at_head.begin() as connection:
        connection.execute(INSERT_FIGURE, eps)
        connection.execute(INSERT_FIGURE, RATING_FIGURE)
    for again in (eps, RATING_FIGURE):
        with pytest.raises(IntegrityError), at_head.begin() as connection:
            connection.execute(INSERT_FIGURE, again)


def test_0030_downgrade_drops_a_stored_backtest_and_upgrades_again(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sector_backtest (id, taken_at, method, fingerprint, settings, "
                "summary) VALUES (1, now(), 'sector-backtest/1', repeat('a', 64), '{}', '{}')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO sector_backtest_month (run_id, month_end, factors, sectors, windows) "
                "VALUES (1, '2024-01-31', '{breadth}', '{}', '{}')"
            )
        )

    command.downgrade(alembic_config, "0029")
    with at_head.connect() as connection:
        tables = connection.scalar(
            text("SELECT count(*) FROM pg_tables WHERE tablename LIKE 'sector_backtest%'")
        )
    assert tables == 0

    command.upgrade(alembic_config, "head")
    with at_head.connect() as connection:
        held = connection.scalar(text("SELECT count(*) FROM sector_backtest"))
    assert held == 0


def test_0033_watches_each_watchlist_candidate_and_refuses_to_downgrade_over_it(
    alembic_config: Config, at_head: Engine
) -> None:
    command.downgrade(alembic_config, "0032")
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
        connection.execute(
            text(
                "INSERT INTO instrument (isin, name, asset_class) "
                "VALUES ('INE040A01034', 'HDFC Bank', 'equity')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO candidate (instrument_id, state, started_at, changed_at) "
                "SELECT id, CASE WHEN isin = 'INE002A01018' THEN 'watchlist' ELSE 'candidate' "
                "END, '2026-11-01T10:00+05:30', '2026-11-02T10:00+05:30' FROM instrument"
            )
        )

    command.upgrade(alembic_config, "head")

    with at_head.connect() as connection:
        found = connection.execute(
            text(
                "SELECT i.isin, w.book, w.origin, w.added_at = '2026-11-02T10:00+05:30', "
                "w.note, w.removed_at FROM watchlist_entry w JOIN instrument i "
                "ON i.id = w.instrument_id"
            )
        ).all()
    assert [tuple(row) for row in found] == [
        ("INE002A01018", "long_term", "candidate", True, None, None)
    ]

    with pytest.raises(RuntimeError, match="1 watchlist entries, their books and notes"):
        command.downgrade(alembic_config, "0032")
    with at_head.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert version == HEAD

    with at_head.begin() as connection:
        connection.execute(text("DELETE FROM watchlist_entry"))
    command.downgrade(alembic_config, "0032")
    command.upgrade(alembic_config, "head")


@pytest.mark.parametrize(
    ("note", "removed_at"),
    [("", None), (" padded ", None), ("Fine", "2026-10-01T10:00+05:30")],
)
def test_a_watchlist_note_is_trimmed_and_a_removal_follows_the_add(
    at_head: Engine, note: str, removed_at: str | None
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO watchlist_entry (instrument_id, book, origin, added_at, note, "
                "removed_at) SELECT id, 'long_term', 'manual', '2026-11-02T10:00+05:30', :note, "
                ":removed_at FROM instrument"
            ),
            {"note": note, "removed_at": removed_at},
        )


def test_0036_downgrade_drops_news_with_the_feeds_responses_and_keeps_upstox_responses(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        for statement in HELD_INSTRUMENT_AND_ARTIFACT:
            connection.execute(text(statement))
        connection.execute(
            text(
                "INSERT INTO raw_artifact (source, name, sha256, content_type, size_bytes, "
                "fetched_at) VALUES ('rbi', 'feed', repeat('b', 64), 'text/xml', 2, now())"
            )
        )
        connection.execute(
            text(
                "INSERT INTO news_item (source, external_id, heading, link, published_at, "
                "published_sent, fetched_at, raw_artifact_id) SELECT 'upstox', "
                "'https://upstox.com/news/a', 'A', 'https://upstox.com/news/a', now(), true, "
                "now(), id FROM raw_artifact WHERE source = 'upstox'"
            )
        )
        connection.execute(
            text(
                "INSERT INTO news_item_instrument (news_item_id, instrument_id) "
                "SELECT n.id, i.id FROM news_item n, instrument i"
            )
        )

    command.downgrade(alembic_config, "0035")

    with at_head.connect() as connection:
        sources = connection.scalars(text("SELECT source FROM raw_artifact")).all()
        tables = connection.scalars(
            text("SELECT tablename FROM pg_tables WHERE tablename LIKE 'news%'")
        ).all()
    assert (sources, tables) == (["upstox"], [])
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO raw_artifact (source, name, sha256, content_type, size_bytes, "
                "fetched_at) VALUES ('pib', 'feed', repeat('c', 64), 'text/xml', 2, now())"
            )
        )
    command.upgrade(alembic_config, "head")


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("heading", " padded "),
        ("summary", ""),
        ("link", "javascript:alert(1)"),
        ("external_id", ""),
    ],
)
def test_a_news_item_is_trimmed_and_links_to_the_web(
    at_head: Engine, column: str, value: str
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[1]))
    values = {
        "external_id": "id",
        "heading": "A",
        "summary": "S",
        "link": "https://www.rbi.org.in/a",
        column: value,
    }
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO news_item (source, external_id, heading, summary, link, "
                "published_at, published_sent, fetched_at, raw_artifact_id) SELECT 'sebi', "
                ":external_id, :heading, :summary, :link, now(), true, now(), id FROM raw_artifact"
            ),
            values,
        )


NSE_FILE_ARTIFACT = (
    "INSERT INTO raw_artifact (source, name, sha256, content_type, size_bytes, fetched_at) "
    "VALUES ('nse_file', 'CF-CA-equities.csv', repeat('e', 64), 'text/csv', 2, now())"
)


def test_0041_downgrade_refuses_while_an_uploaded_actions_file_is_held(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(NSE_FILE_ARTIFACT))
        connection.execute(
            text(
                "INSERT INTO action_file (file_name, uploaded_at, raw_artifact_id, lines, "
                "added, already_stored, listed_by_upstox, dividends, other, "
                "problems) SELECT 'CF-CA-equities.csv', now(), id, 0, 0, 0, 0, 0, 0, '[]' "
                "FROM raw_artifact"
            )
        )

    with pytest.raises(RuntimeError, match="1 uploaded corporate actions files"):
        command.downgrade(alembic_config, "0040")


def test_0041_downgrade_forgets_a_files_raw_copy_and_keeps_the_ledger_action_it_matched(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(text(HELD_INSTRUMENT_AND_ARTIFACT[0]))
        connection.execute(text(NSE_FILE_ARTIFACT))
        connection.execute(
            text(
                "INSERT INTO corporate_action (instrument_id, type, ex_date, ratio_from, "
                "ratio_to, confirmed_at, source, raw_artifact_id) SELECT i.id, 'bonus', "
                "'2024-10-28', 1, 1, now(), 'manual', a.id FROM instrument i, raw_artifact a"
            )
        )

    command.downgrade(alembic_config, "0040")

    with at_head.connect() as connection:
        artifacts = connection.scalar(text("SELECT count(*) FROM raw_artifact"))
        action = connection.execute(
            text("SELECT ex_date, raw_artifact_id FROM corporate_action")
        ).one()
    assert (artifacts, tuple(action)) == (0, (date(2024, 10, 28), None))
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(text(NSE_FILE_ARTIFACT))


def test_0047_downgrade_drops_a_demerger_with_the_lots_of_both_companies(
    alembic_config: Config, at_head: Engine
) -> None:
    with at_head.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO instrument (isin, symbol, name, asset_class) VALUES "
                "('INE0D0A01010', 'MOTHERCO', 'Motherco', 'equity'), "
                "('INE0D0B01018', 'SPUNCO', 'Spunco', 'equity'), "
                "('INE0D0C01016', 'OTHERCO', 'Otherco', 'equity')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO account (kind, institution, number) VALUES ('demat', 'Groww', 'Main')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO transaction (account_id, instrument_id, type, trade_date, quantity, "
                "price, amount, source, source_ref) SELECT a.id, i.id, 'buy', '2021-03-10', 10, "
                "100, 1000, 'manual', i.symbol FROM account a, instrument i "
                "WHERE i.symbol <> 'SPUNCO'"
            )
        )
        connection.execute(
            text(
                "INSERT INTO lot (account_id, instrument_id, acquired_on, original_quantity, "
                "remaining_quantity, unit_cost, transaction_id) SELECT t.account_id, "
                "t.instrument_id, t.trade_date, 10, 10, 100, t.id FROM transaction t"
            )
        )
        connection.execute(
            text(
                "INSERT INTO corporate_action (instrument_id, type, ex_date, ratio_from, ratio_to, "
                "child_instrument_id, cost_share_percent, confirmed_at, source) SELECT p.id, "
                "'demerger', '2024-01-15', 1, 1, c.id, 30, now(), 'manual' "
                "FROM instrument p, instrument c "
                "WHERE p.symbol = 'MOTHERCO' AND c.symbol = 'SPUNCO'"
            )
        )
        connection.execute(
            text(
                "INSERT INTO lot (account_id, instrument_id, acquired_on, available_from, "
                "original_quantity, remaining_quantity, unit_cost, corporate_action_id, "
                "parent_lot_id) SELECT l.account_id, a.child_instrument_id, l.acquired_on, "
                "a.ex_date, 10, 10, 30, a.id, l.id FROM lot l JOIN corporate_action a "
                "ON a.instrument_id = l.instrument_id"
            )
        )

    command.downgrade(alembic_config, "0046")

    with at_head.connect() as connection:
        actions = connection.scalar(text("SELECT count(*) FROM corporate_action"))
        left = connection.scalars(
            text("SELECT i.symbol FROM lot l JOIN instrument i ON i.id = l.instrument_id")
        ).all()
    assert (actions, left) == (0, ["OTHERCO"])


def test_0049_downgrade_drops_fund_picks_suggestions_and_keeps_the_rest(
    alembic_config: Config, at_head: Engine
) -> None:
    suggestion = (
        "INSERT INTO suggestion (kind, key, detail, headline, action, created_at, state, "
        "state_changed_at) VALUES (:kind, :key, '{}', 'h', 'a', now(), 'open', now())"
    )
    with at_head.begin() as connection:
        connection.execute(text(suggestion), {"kind": "fund_picks", "key": "fund_picks:x"})
        connection.execute(text(suggestion), {"kind": "data_health", "key": "job_run:1"})
        connection.execute(
            text(
                "INSERT INTO notification (suggestion_id, channel, status, attempted_at, "
                "delivered_at) "
                "SELECT id, 'in_app', 'delivered', now(), now() FROM suggestion"
            )
        )

    command.downgrade(alembic_config, "0048")

    with at_head.connect() as connection:
        kept = connection.scalars(text("SELECT kind FROM suggestion")).all()
        sent = connection.scalar(text("SELECT count(*) FROM notification"))
    assert (kept, sent) == (["data_health"], 1)
    with pytest.raises(IntegrityError), at_head.begin() as connection:
        connection.execute(text(suggestion), {"kind": "fund_picks", "key": "fund_picks:y"})
