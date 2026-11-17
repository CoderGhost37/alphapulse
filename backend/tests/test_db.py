from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, text

import alphapulse.models  # noqa: F401  (registers every table on Base.metadata)
from alphapulse.db import Base, database_url
from alphapulse.settings import Settings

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
