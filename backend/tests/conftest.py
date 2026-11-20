import os
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from alphapulse.db import create_db_engine
from alphapulse.settings import Settings

BACKEND = Path(__file__).resolve().parents[1]


def pytest_configure(config: pytest.Config) -> None:
    if "DATABASE_URL" not in os.environ:
        pytest.exit('DATABASE_URL is not set. Run: eval "$(../scripts/dev-db)"', returncode=2)


@pytest.fixture
def alembic_config() -> Config:
    return Config(BACKEND / "alembic.ini")


@pytest.fixture
def engine(alembic_config: Config) -> Iterator[Engine]:
    command.upgrade(alembic_config, "head")
    engine = create_db_engine(Settings())
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session on the migrated schema whose writes are rolled back after the test."""
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        yield session
        session.close()
        transaction.rollback()


@pytest.fixture
def clean_ops(engine: Engine) -> Iterator[Engine]:
    """For tests whose code commits: empties the job, calendar, AMFI, macro, universe,
    Sources and theme tables around the test.
    """

    def truncate() -> None:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "TRUNCATE extraction_sector, extraction_quote, extraction_proposal, "
                    "extraction_run, sector_activity_series, sector_score, sector_factor_value, "
                    "research_run_factor, research_run, sector_backtest_month, sector_backtest, "
                    "theme_sector_exposure, theme_evidence, theme, job_run, market_day, "
                    "market_calendar_year, "
                    "user_settings, amfi_nav_fetch, amfi_history_window, nav_snapshot, scheme, "
                    "document_page, "
                    "document_parse, source_document, raw_artifact, "
                    "audit_log, macro_series_edition, macro_publication, macro_observation, "
                    "macro_series, cap_list_capture, cap_list_entry, cap_list, instrument_sector, "
                    "index_membership, index_import, sector, price_bar, index_bar, "
                    "fundamental_snapshot, per_share_snapshot, shareholding_snapshot, "
                    "auditor_concern, thesis, candidate, report_figure, research_report, "
                    "instrument, upstox_instrument, auth_session, auth_failure, auth_credential "
                    "RESTART IDENTITY CASCADE"
                )
            )

    truncate()
    yield engine
    truncate()


class FakeClock:
    """A clock that moves only when told, one second per reading unless frozen."""

    def __init__(self, start: datetime, step: timedelta = timedelta(seconds=1)) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> datetime:
        reading = self.now
        self.now += self.step
        return reading
