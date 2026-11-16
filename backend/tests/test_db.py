from pathlib import Path

from alembic import command
from alembic.config import Config

from alphapulse.db import database_url
from alphapulse.settings import Settings

BACKEND = Path(__file__).resolve().parents[1]


def test_migrations_round_trip_and_match_models() -> None:
    config = Config(BACKEND / "alembic.ini")
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)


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
