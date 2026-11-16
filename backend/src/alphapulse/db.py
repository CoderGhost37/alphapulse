from sqlalchemy import URL, Engine, MetaData, create_engine, make_url, text
from sqlalchemy.orm import DeclarativeBase

from alphapulse.settings import Settings


class Base(DeclarativeBase):
    # Stable constraint names keep Alembic autogenerate diffs deterministic.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def database_url(settings: Settings) -> URL:
    url = make_url(settings.database_url).set(drivername="postgresql+psycopg")
    if settings.database_password_file:
        url = url.set(password=settings.database_password_file.read_text().strip())
    return url


def create_db_engine(settings: Settings) -> Engine:
    return create_engine(
        database_url(settings), pool_pre_ping=True, connect_args={"connect_timeout": 5}
    )


def check_database(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.execute(text("select 1"))
