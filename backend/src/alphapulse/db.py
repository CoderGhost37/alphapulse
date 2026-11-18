import enum
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, ClassVar

from sqlalchemy import URL, DateTime, Engine, Enum, MetaData, Numeric, create_engine, make_url, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, mapped_column

from alphapulse.settings import Settings

# Each scale is above what any source sends, because Postgres rounds extra digits silently.
Money = Annotated[Decimal, mapped_column(Numeric(18, 4))]
Price = Annotated[Decimal, mapped_column(Numeric(20, 8))]
Quantity = Annotated[Decimal, mapped_column(Numeric(20, 6))]
# INR crore exactly as a source states it, never rounded. AMFI's six-month averages are Excel
# doubles written out to as many as 20 decimal places, such as 0.00049799999999999996, and are
# kept digit for digit so they match the file. Fourteen digits before the point is far above
# any company's market cap.
CRORE_PRECISION, CRORE_SCALE = 38, 24
Crore = Annotated[Decimal, mapped_column(Numeric(CRORE_PRECISION, CRORE_SCALE))]
# US dollars spent on a provider such as OpenAI, to a millionth of a dollar.
Usd = Annotated[Decimal, mapped_column(Numeric(12, 6))]


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        datetime: DateTime(timezone=True),
        enum.Enum: Enum(
            enum.Enum,
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
            values_callable=lambda members: [member.value for member in members],
        ),
        dict[str, Any]: JSONB,
    }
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
