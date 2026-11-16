from alembic import context

from alphapulse.db import Base, create_db_engine
from alphapulse.logs import setup_logging
from alphapulse.settings import Settings

settings = Settings()
setup_logging(settings.log_level)
engine = create_db_engine(settings)

try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
