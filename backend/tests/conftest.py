import contextlib
import functools
import logging
import os
import re
import subprocess
import sys
import time
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from psycopg.conninfo import conninfo_to_dict
from redis import Redis
from sqlalchemy import Connection, Engine, create_engine, func, make_url, text, update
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
    subprocess.run([CLI, "--help"], capture_output=True, check=True, timeout=60)
    return time.monotonic() - started


def host_limit(seconds: float) -> float:
    """A wait that takes `seconds` on a quiet host, plus five start-ups of the command as this
    host runs now. Other work on the host slows a test but does not fail it, and a hang still
    fails.
    """
    return seconds + 5 * _start_up_seconds()


def _main_checkout() -> Path:
    """The main repository checkout whose `.data/postgres` and `.data/redis` hold the deployed
    app's live stores, even when this worktree lives outside `.claude/worktrees/`.
    """
    root = BACKEND.parent
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        return (root / result.stdout.strip()).resolve().parent
    return Path(str(root).split("/.claude/worktrees/")[0]).resolve()


# The checkout the deployed app runs from: its Postgres holds `alphapulse_app`.
MAIN_CHECKOUT = _main_checkout()
_TEST_DB_NAME = re.compile(r"^alphapulse(_(gw[0-9]+|template))?$")
_WORKER_ID = re.compile(r"^gw[0-9]+$")
_LOOPBACK_PG_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
_LOOPBACK_REDIS_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "redis"})


def _psycopg_url(url: str) -> str:
    return re.sub(r"^postgresql\+[^:]+://", "postgresql://", url)


def _validate_test_database_url(
    url: str,
    *,
    main_checkout: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    """Validate that `url` resolves to a known test Postgres endpoint and never to the
    deployed `alphapulse_app` database or the main checkout's live `.data/postgres` cluster.
    """
    environ = os.environ if env is None else env
    checkout = MAIN_CHECKOUT if main_checkout is None else main_checkout.resolve()
    live_pgdata = (checkout / ".data" / "postgres").resolve()

    if environ.get("PGSERVICE"):
        raise ValueError("refusing: PGSERVICE is set")
    try:
        info = conninfo_to_dict(_psycopg_url(url))
    except Exception as exc:
        raise ValueError(f"refusing: invalid DATABASE_URL ({exc})") from exc
    if info.get("service"):
        raise ValueError("refusing: DATABASE_URL specifies a pg service")

    dbname = str(info.get("dbname") or environ.get("PGDATABASE") or "")
    if "alphapulse_app" in unquote(url) or not _TEST_DB_NAME.fullmatch(dbname):
        raise ValueError(f"refusing: DATABASE_URL database {dbname!r} is not a test database")

    raw_host = str(info.get("host") or environ.get("PGHOST") or "")
    raw_hostaddr = str(info.get("hostaddr") or environ.get("PGHOSTADDR") or "")
    hosts = [h.strip() for h in raw_host.split(",") if h.strip()]
    hostaddrs = [a.strip() for a in raw_hostaddr.split(",") if a.strip()]
    if not hosts and not hostaddrs:
        raise ValueError("refusing: DATABASE_URL has no explicit test host")
    for addr in hostaddrs:
        if addr not in {"127.0.0.1", "::1"}:
            raise ValueError(f"refusing: DATABASE_URL hostaddr {addr!r} is not loopback")
    for host in hosts:
        if host in _LOOPBACK_PG_HOSTS:
            continue
        resolved = Path(host).resolve()
        if resolved == live_pgdata or live_pgdata in resolved.parents:
            raise ValueError("refusing: DATABASE_URL resolves to the deployed app's Postgres")
        if resolved.parent.name != ".data" or resolved.name not in {"postgres-test", "postgres"}:
            raise ValueError(f"refusing: DATABASE_URL host {resolved} is not a test Postgres dir")


def _refuse_the_deployed_database(url: str) -> None:
    try:
        _validate_test_database_url(url)
    except ValueError as exc:
        pytest.exit(str(exc), returncode=2)


def _validate_test_redis_url(url: str, *, main_checkout: Path | None = None) -> None:
    """Validate that `url` points at a test Redis endpoint and never at the main checkout's
    live `.data/redis` socket.
    """
    checkout = MAIN_CHECKOUT if main_checkout is None else main_checkout.resolve()
    live_redis_dir = (checkout / ".data" / "redis").resolve()
    parts = urlsplit(url)
    if parts.scheme in {"redis", "rediss"}:
        if parts.hostname not in _LOOPBACK_REDIS_HOSTS:
            raise ValueError(f"refusing: REDIS_URL host {parts.hostname!r} is not loopback")
        return
    if parts.scheme in {"unix", "unixs"}:
        if parts.netloc:
            raise ValueError(
                f"refusing: REDIS_URL unix socket has unexpected netloc {parts.netloc!r}"
            )
        raw_path = unquote(parts.path) or (parse_qs(parts.query).get("path") or [""])[0]
        if not raw_path:
            raise ValueError("refusing: REDIS_URL unix socket path is empty")
        sock = Path(raw_path).resolve()
        parent = sock.parent.resolve()
        if sock == live_redis_dir or parent == live_redis_dir or live_redis_dir in sock.parents:
            raise ValueError("refusing: REDIS_URL resolves to the deployed app's Redis")
        if parent.parent.name != ".data" or parent.name not in {
            "redis-test",
            "test-workers",
            "redis",
        }:
            raise ValueError(f"refusing: REDIS_URL socket {sock} is not a test Redis socket")
        return
    raise ValueError(f"refusing: unsupported REDIS_URL scheme {parts.scheme!r}")


def _refuse_the_deployed_redis(url: str) -> None:
    try:
        _validate_test_redis_url(url)
    except ValueError as exc:
        pytest.exit(str(exc), returncode=2)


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
    if isinstance(count, int):
        return count
    if count in {"auto", "logical"}:
        return os.cpu_count() or 1
    return 0


@contextlib.contextmanager
def _preserve_logging() -> Iterator[None]:
    """Keep pytest's log handlers (including `caplog`), root level and warning capture intact
    across `alembic` commands, whose `migrations/env.py` calls `setup_logging()`.
    """
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    saved_showwarning = warnings.showwarning
    root.handlers.clear()
    try:
        yield
    finally:
        for handler in root.handlers[:]:
            root.removeHandler(handler)
            handler.close()
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
        warnings.showwarning = saved_showwarning


def _ensure_template(base: str) -> None:
    _refuse_the_deployed_database(base)
    admin_url = _psycopg_url(_named(base, "postgres"))
    with psycopg.connect(admin_url, autocommit=True) as server:
        found = server.execute("SELECT 1 FROM pg_database WHERE datname = %s", [TEMPLATE])
        existed = found.fetchone() is not None
        if not existed:
            server.execute(f"CREATE DATABASE {TEMPLATE}")
    template = create_engine(make_url(_named(base, TEMPLATE)).set(drivername="postgresql+psycopg"))
    try:
        at_head = _revision(template) == _head()
    finally:
        template.dispose()
    if not at_head:
        if existed:
            # Recreate cleanly so switching to a branch with an older Alembic head never fails.
            with psycopg.connect(admin_url, autocommit=True) as server:
                server.execute(f"DROP DATABASE IF EXISTS {TEMPLATE} WITH (FORCE)")
                server.execute(f"CREATE DATABASE {TEMPLATE}")
        os.environ["DATABASE_URL"] = _named(base, TEMPLATE)
        try:
            with _preserve_logging():
                command.upgrade(Config(BACKEND / "alembic.ini"), "head")
        finally:
            os.environ["DATABASE_URL"] = base


def _provision_worker_db(base: str, worker: str, *, force_recreate: bool) -> None:
    _refuse_the_deployed_database(base)
    if not _WORKER_ID.fullmatch(worker):
        pytest.exit(f"refusing: unexpected xdist worker id {worker!r}", returncode=2)
    dbname = f"alphapulse_{worker}"
    admin_url = _psycopg_url(_named(base, "postgres"))
    with psycopg.connect(admin_url, autocommit=True) as server:
        if not force_recreate:
            found = server.execute("SELECT 1 FROM pg_database WHERE datname = %s", [dbname])
            if found.fetchone() is not None:
                return
        if (
            server.execute("SELECT 1 FROM pg_database WHERE datname = %s", [TEMPLATE]).fetchone()
            is None
        ):
            _ensure_template(base)
        server.execute(f"DROP DATABASE IF EXISTS {dbname} WITH (FORCE)")
        server.execute(f"CREATE DATABASE {dbname} TEMPLATE {TEMPLATE} STRATEGY FILE_COPY")


def _provision(base: str, workers: int) -> None:
    _ensure_template(base)
    for n in range(workers):
        _provision_worker_db(base, f"gw{n}", force_recreate=True)


def _worker_redis(worker: str) -> str:
    if not _WORKER_ID.fullmatch(worker):
        pytest.exit(f"refusing: unexpected xdist worker id {worker!r}", returncode=2)
    STORES.mkdir(parents=True, exist_ok=True)
    socket = STORES / f"{worker}.sock"
    sock_bytes = len(str(socket).encode("utf-8"))
    if sock_bytes >= 107:
        pytest.exit(
            f"worker redis socket path exceeds 106 bytes ({sock_bytes}): {socket}",
            returncode=2,
        )
    ping = ["redis-cli", "-s", str(socket), "ping"]
    if subprocess.run(ping, capture_output=True).returncode != 0:
        socket.unlink(missing_ok=True)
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
    subprocess.run(["redis-cli", "-s", str(socket), "flushall"], capture_output=True, check=True)
    return f"unix://{socket}"


def pytest_configure(config: pytest.Config) -> None:
    if "DATABASE_URL" not in os.environ:
        pytest.exit('DATABASE_URL is not set. Run: eval "$(../scripts/test-db)"', returncode=2)
    base_db_url = os.environ["DATABASE_URL"]
    _refuse_the_deployed_database(base_db_url)
    if WORKER:
        _provision_worker_db(base_db_url, WORKER, force_recreate=False)
        os.environ["DATABASE_URL"] = _named(base_db_url, f"alphapulse_{WORKER}")
        os.environ["REDIS_URL"] = _worker_redis(WORKER)
        os.environ["RAW_DATA_DIR"] = str(STORES / f"raw-{WORKER}")
    elif _workers(config):
        _provision(base_db_url, _workers(config))
    if "REDIS_URL" not in os.environ:
        pytest.exit('REDIS_URL is not set. Run: eval "$(../scripts/test-redis)"', returncode=2)
    _refuse_the_deployed_redis(os.environ["REDIS_URL"])
    # Every connection of the run and of its child processes commits without waiting for
    # the disk: about 1 ms a commit in place of 13 to 18 on the VPS. It is a setting of each
    # connection, so the server and its other databases keep theirs.
    existing_pgoptions = os.environ.get("PGOPTIONS", "")
    if "synchronous_commit=off" not in existing_pgoptions:
        os.environ["PGOPTIONS"] = f"{existing_pgoptions} -c synchronous_commit=off".strip()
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
    saved_showwarning = warnings.showwarning
    yield
    for handler in root.handlers[:]:
        if any(isinstance(f, RedactingFilter) for f in handler.filters):
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)
    warnings.showwarning = saved_showwarning


_active_shared_engine: list[Engine | None] = [None]


@pytest.fixture
def alembic_config() -> Iterator[Config]:
    yield Config(BACKEND / "alembic.ini")
    if _active_shared_engine[0] is not None:
        # The test may have changed or rebuilt the schema without requesting `engine`: dispose
        # pooled connections so none keep statements prepared against replaced tables or types.
        _active_shared_engine[0].dispose()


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
    _active_shared_engine[0] = engine
    try:
        yield engine
    finally:
        _active_shared_engine[0] = None
        engine.dispose()


@pytest.fixture
def engine(_shared_engine: Engine, request: pytest.FixtureRequest) -> Iterator[Engine]:
    """One engine for the run, so a test does not pay for new connections: two thirds of a
    second each on a loaded VPS.
    """
    # Asking for the revision costs one query. Running the upgrade on every test cost minutes
    # of the suite, and a test that leaves the schema elsewhere is still put right here.
    if _revision(_shared_engine) != _head():
        with _preserve_logging():
            command.upgrade(Config(BACKEND / "alembic.ini"), "head")
        _shared_engine.dispose()
    yield _shared_engine
    if "alembic_config" in request.fixturenames:
        # The test changed the schema: no pooled connection keeps a statement prepared
        # against the tables it replaced.
        _shared_engine.dispose()


@pytest.fixture
def redis() -> Iterator[Redis]:
    """A client on the test Redis, emptied before and after the test."""
    url = os.environ["REDIS_URL"]
    _refuse_the_deployed_redis(url)
    client = Redis.from_url(url)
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
    "fund_goal",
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
    "cas_import",
    "index_valuation",
    "valuation_upload",
    "daily_day",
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
