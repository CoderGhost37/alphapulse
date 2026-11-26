import functools
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from redis import Redis
from sqlalchemy import Connection, Engine, create_engine, func, text, update
from sqlalchemy.orm import Session

from alphapulse import auth
from alphapulse.db import Base, create_db_engine
from alphapulse.logs import RedactingFilter
from alphapulse.models import TaxProfile
from alphapulse.settings import Settings
from alphapulse.tax.profile import SEEDED_PROFILE

BACKEND = Path(__file__).resolve().parents[1]
CLI = str(Path(sys.executable).parent / "alphapulse")


@functools.cache
def _start_up_seconds() -> float:
    """How long the `alphapulse` command takes to start on this host, timed once a run."""
    started = time.monotonic()
    subprocess.run([CLI, "--help"], capture_output=True, check=True)
    return time.monotonic() - started


def host_limit(seconds: float) -> float:
    """A wait that takes `seconds` on a quiet host, plus five start-ups of the command as this
    host runs now. Other work on the host slows a test but does not fail it, and a hang still
    fails.
    """
    return seconds + 5 * _start_up_seconds()


# The checkout the deployed app runs from: its Postgres holds `alphapulse_app`.
MAIN_CHECKOUT = Path(str(BACKEND.parent).split("/.claude/worktrees/")[0])


def _refuse_the_deployed_database(url: str) -> None:
    host = re.search(r"[?&]host=([^&]+)", url)
    deployed = host is not None and Path(host[1]) == MAIN_CHECKOUT / ".data" / "postgres"
    if deployed or "alphapulse_app" in url:
        pytest.exit("refusing: DATABASE_URL is the deployed app's Postgres", returncode=2)


# --- parallel runs: a database, a Redis server and a raw-file directory per worker ---------
#
# `pytest -n 2` runs the suite in two worker processes. Before they start, the controller
# migrates a template database that no test connects to and copies it to one database per
# worker. Each worker then points DATABASE_URL, REDIS_URL and RAW_DATA_DIR at its own, so its
# child processes inherit them and two workers never meet. A Redis database number would not
# do: pub/sub channels are shared by every database of a server.

WORKER = os.environ.get("PYTEST_XDIST_WORKER")
STORES = BACKEND.parent / ".data" / "test-workers"
TEMPLATE = "alphapulse_template"


def _named(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{database}"))


def _workers(config: pytest.Config) -> int:
    count = getattr(config.option, "numprocesses", None)
    return count if isinstance(count, int) else 0


def _provision(base: str, workers: int) -> None:
    with psycopg.connect(_named(base, "postgres"), autocommit=True) as server:
        found = server.execute("SELECT 1 FROM pg_database WHERE datname = %s", [TEMPLATE])
        if found.fetchone() is None:
            server.execute(f"CREATE DATABASE {TEMPLATE}")
    template = create_engine(_named(base, TEMPLATE))
    try:
        if _revision(template) != _head():
            os.environ["DATABASE_URL"] = _named(base, TEMPLATE)
            try:
                command.upgrade(Config(BACKEND / "alembic.ini"), "head")
            finally:
                os.environ["DATABASE_URL"] = base
    finally:
        template.dispose()
    with psycopg.connect(_named(base, "postgres"), autocommit=True) as server:
        for n in range(workers):
            server.execute(f"DROP DATABASE IF EXISTS alphapulse_gw{n} WITH (FORCE)")
            server.execute(
                f"CREATE DATABASE alphapulse_gw{n} TEMPLATE {TEMPLATE} STRATEGY FILE_COPY"
            )


def _worker_redis(worker: str) -> str:
    STORES.mkdir(parents=True, exist_ok=True)
    socket = STORES / f"{worker}.sock"
    ping = ["redis-cli", "-s", str(socket), "ping"]
    if subprocess.run(ping, capture_output=True).returncode != 0:
        subprocess.run(
            [
                "redis-server",
                "--port",
                "0",
                "--unixsocket",
                str(socket),
                "--unixsocketperm",
                "700",
                "--save",
                "",
                "--appendonly",
                "no",
                "--daemonize",
                "yes",
                "--pidfile",
                str(STORES / f"{worker}.pid"),
                "--logfile",
                str(STORES / f"{worker}.log"),
                "--dir",
                str(STORES),
            ],
            check=True,
        )
        deadline = time.monotonic() + 30
        while subprocess.run(ping, capture_output=True).returncode != 0:
            assert time.monotonic() < deadline, f"redis for {worker} did not start"
            time.sleep(0.1)
    return f"unix://{socket}"


def pytest_configure(config: pytest.Config) -> None:
    if "DATABASE_URL" not in os.environ:
        pytest.exit('DATABASE_URL is not set. Run: eval "$(../scripts/test-db)"', returncode=2)
    _refuse_the_deployed_database(os.environ["DATABASE_URL"])
    if WORKER:
        os.environ["DATABASE_URL"] = _named(os.environ["DATABASE_URL"], f"alphapulse_{WORKER}")
        os.environ["REDIS_URL"] = _worker_redis(WORKER)
        os.environ["RAW_DATA_DIR"] = str(STORES / f"raw-{WORKER}")
    elif _workers(config):
        _provision(os.environ["DATABASE_URL"], _workers(config))
    if "REDIS_URL" not in os.environ:
        pytest.exit('REDIS_URL is not set. Run: eval "$(../scripts/dev-redis)"', returncode=2)
    # Every connection of the run and of its child processes commits without waiting for
    # the disk: about 1 ms a commit in place of 13 to 18 on the VPS. It is a setting of each
    # connection, so the server and its other databases keep theirs.
    os.environ["PGOPTIONS"] = f"{os.environ.get('PGOPTIONS', '')} -c synchronous_commit=off"
    config.addinivalue_line(
        "markers", "full_scrypt: hash passwords at the app's cost, for a test of that cost"
    )


@pytest.fixture(autouse=True)
def _test_cost_scrypt(request: pytest.FixtureRequest) -> Iterator[None]:
    """Hashes new passwords at n = 2^10 in this process, unless the test is marked
    `full_scrypt`. A hash names its own parameters, so verifying is unchanged, and the
    app's cost of 2^15 is a third of a second to a second a hash on the VPS.
    """
    if request.node.get_closest_marker("full_scrypt"):
        yield
        return
    app_cost = auth._SCRYPT_N
    auth._SCRYPT_N = 2**10
    yield
    auth._SCRYPT_N = app_cost


@pytest.fixture(autouse=True)
def _undo_setup_logging() -> Iterator[None]:
    """Removes the root handler that `setup_logging` installs when a test runs a command in
    this process, so later tests see records as the code logged them, whatever ran before.
    """
    root = logging.getLogger()
    level = root.level
    yield
    for handler in root.handlers[:]:
        if any(isinstance(f, RedactingFilter) for f in handler.filters):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)
    logging.captureWarnings(False)


@pytest.fixture
def alembic_config() -> Config:
    return Config(BACKEND / "alembic.ini")


@functools.cache
def _head() -> str | None:
    return ScriptDirectory.from_config(Config(BACKEND / "alembic.ini")).get_current_head()


def _revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        if connection.scalar(text("SELECT to_regclass('alembic_version')")) is None:
            return None
        found: str | None = connection.scalar(text("SELECT version_num FROM alembic_version"))
        return found


@pytest.fixture(scope="session")
def _shared_engine() -> Iterator[Engine]:
    engine = create_db_engine(Settings())
    yield engine
    engine.dispose()


@pytest.fixture
def engine(_shared_engine: Engine, request: pytest.FixtureRequest) -> Iterator[Engine]:
    """One engine for the run, so a test does not pay for new connections: two thirds of a
    second each on a loaded VPS.
    """
    # Asking for the revision costs one query. Running the upgrade on every test cost minutes
    # of the suite, and a test that leaves the schema elsewhere is still put right here.
    if _revision(_shared_engine) != _head():
        command.upgrade(Config(BACKEND / "alembic.ini"), "head")
    yield _shared_engine
    if "alembic_config" in request.fixturenames:
        # The test changed the schema: no pooled connection keeps a statement prepared
        # against the tables it replaced.
        _shared_engine.dispose()


@pytest.fixture
def redis() -> Iterator[Redis]:
    """A client on the test Redis, emptied before and after the test."""
    client = Redis.from_url(os.environ["REDIS_URL"])
    client.flushdb()
    yield client
    client.flushdb()
    client.close()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session on the migrated schema whose writes are rolled back after the test."""
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        yield session
        session.close()
        transaction.rollback()


CLEAN_OPS_TABLES = (
    "extraction_sector",
    "extraction_quote",
    "extraction_proposal",
    "extraction_run",
    "sector_activity_series",
    "sector_score",
    "sector_factor_value",
    "research_run_factor",
    "research_run",
    "sector_backtest_month",
    "sector_backtest",
    "theme_sector_exposure",
    "theme_evidence",
    "theme",
    "job_run",
    "market_day",
    "market_calendar_year",
    "user_settings",
    "amfi_nav_fetch",
    "amfi_history_window",
    "fund_metric_snapshot",
    "amfi_ter",
    "amfi_ter_link",
    "amfi_ter_line",
    "amfi_ter_file",
    "nav_snapshot",
    "scheme",
    "document_page",
    "document_parse",
    "source_document",
    "raw_artifact",
    "audit_log",
    "macro_series_edition",
    "macro_publication",
    "macro_observation",
    "macro_series",
    "cap_list_capture",
    "cap_list_entry",
    "cap_list",
    "instrument_sector",
    "index_membership",
    "index_import",
    "sector",
    "price_bar",
    "index_bar",
    "fundamental_snapshot",
    "per_share_snapshot",
    "shareholding_snapshot",
    "auditor_concern",
    "watchlist_entry",
    "thesis",
    "candidate",
    "report_figure",
    "research_report",
    "news_item_instrument",
    "news_item",
    "instrument",
    "upstox_instrument",
    "auth_session",
    "auth_failure",
    "auth_credential",
    "portfolio_lock",
    "portfolio_unlock",
    "portfolio_unlock_failure",
    "tax_rule",
    "scheme_tax_class",
    "provider_status",
    "account",
    "transaction",
    "lot",
    "lot_match",
    "corporate_action",
    "cash_flow",
    "index_valuation",
    "valuation_upload",
    "picks_plan_line",
    "picks_plan",
    "trendcalm_run",
    "trendcalm_review",
)

# A sequence a rolled-back insert advanced leaves its table empty, so it is found by itself.
_ADVANCED_SEQUENCES = text(
    "SELECT format('%I.%I', s.schemaname, s.sequencename) "
    "FROM pg_sequences s "
    "JOIN pg_class c ON c.relname = s.sequencename AND c.relkind = 'S' "
    "JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = s.schemaname "
    "JOIN pg_depend d ON d.objid = c.oid AND d.deptype IN ('a', 'i') "
    "JOIN pg_class t ON t.oid = d.refobjid "
    "WHERE s.schemaname = 'public' AND s.last_value IS NOT NULL AND t.relname = ANY(:tables)"
)
_CASCADE = text(
    "WITH RECURSIVE reached AS ("
    "  SELECT oid FROM pg_class WHERE relnamespace = 'public'::regnamespace "
    "  AND relname = ANY(:tables) "
    "  UNION "
    "  SELECT k.conrelid FROM pg_constraint k JOIN reached r ON k.confrelid = r.oid "
    "  WHERE k.contype = 'f'"
    ") SELECT relname FROM pg_class JOIN reached USING (oid) ORDER BY relname"
)
_cleaned_tables: dict[str | None, tuple[str, ...]] = {}


def _cleaned(connection: Connection) -> tuple[str, ...]:
    """`CLEAN_OPS_TABLES` and every table a TRUNCATE ... CASCADE of them reaches, read once
    for each schema revision.
    """
    revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if revision not in _cleaned_tables:
        found = connection.scalars(_CASCADE, {"tables": list(CLEAN_OPS_TABLES)}).all()
        _cleaned_tables[revision] = tuple(found)
    return _cleaned_tables[revision]


# Children before their parents, so a DELETE never trips a foreign key.
_DELETE_ORDER = {table.name: n for n, table in enumerate(reversed(Base.metadata.sorted_tables))}
# Whether the last test was a `clean_ops` one that emptied the tables after itself.
_left_clean = [False]


def pytest_runtest_setup(item: pytest.Item) -> None:
    if "clean_ops" not in getattr(item, "fixturenames", ()):
        # A test without clean_ops may still advance a sequence with a rolled-back insert.
        _left_clean[0] = False


def _empty(engine: Engine) -> None:
    with engine.begin() as connection:
        tables = _cleaned(connection)
        held = connection.scalars(
            text(
                " UNION ALL ".join(
                    f"SELECT '{table}' WHERE EXISTS (SELECT 1 FROM {table})"  # noqa: S608
                    for table in tables
                )
            )
        ).all()
        for table in sorted(held, key=_DELETE_ORDER.__getitem__):
            connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        for sequence in connection.scalars(_ADVANCED_SEQUENCES, {"tables": list(tables)}):
            connection.execute(text(f"ALTER SEQUENCE {sequence} RESTART"))
        connection.execute(
            update(TaxProfile).values(updated_at=func.now(), **asdict(SEEDED_PROFILE))
        )


@pytest.fixture
def clean_ops(engine: Engine) -> Iterator[Engine]:
    """For tests whose code commits: empties the job, calendar, AMFI, macro, universe,
    Sources, theme and tax tables around the test, and puts back the seeded tax profile.

    It leaves the tables as `TRUNCATE CLEAN_OPS_TABLES RESTART IDENTITY CASCADE` would: it
    deletes the rows of the tables that hold any, children first, and restarts the sequences
    that moved. A TRUNCATE makes new files for every table it reaches and took most of a
    second for a few small tables on the VPS; deleting a few rows takes a tenth of that. The
    work before the test is skipped when the test before it was one of these and emptied the
    tables after itself.
    """
    if not _left_clean[0]:
        _empty(engine)
    _left_clean[0] = False
    yield engine
    _empty(engine)
    _left_clean[0] = True


class FakeClock:
    """A clock that moves only when told, one second per reading unless frozen."""

    def __init__(self, start: datetime, step: timedelta = timedelta(seconds=1)) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> datetime:
        reading = self.now
        self.now += self.step
        return reading
