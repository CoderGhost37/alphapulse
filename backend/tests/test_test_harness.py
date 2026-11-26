"""Safety and isolation checks for the test harness itself."""

import logging
from pathlib import Path
from urllib.parse import quote

import pytest
from conftest import _preserve_logging, _validate_test_database_url, _validate_test_redis_url

from alphapulse.logs import RedactingFilter, setup_logging


def _checkout_layout(tmp_path: Path) -> tuple[Path, Path]:
    main = tmp_path / "main"
    worktree = tmp_path / "other-worktree"
    (main / ".data" / "postgres").mkdir(parents=True)
    (main / ".data" / "postgres-test").mkdir(parents=True)
    (main / ".data" / "redis").mkdir(parents=True)
    (main / ".data" / "redis-test").mkdir(parents=True)
    (worktree / ".data" / "postgres").mkdir(parents=True)
    (worktree / ".data" / "postgres-test").mkdir(parents=True)
    (worktree / ".data" / "redis").mkdir(parents=True)
    (worktree / ".data" / "redis-test").mkdir(parents=True)
    (worktree / ".data" / "test-workers").mkdir(parents=True)
    return main, worktree


def test_database_guard_refuses_live_targets_and_bypasses(tmp_path: Path) -> None:
    main, worktree = _checkout_layout(tmp_path)
    live_pg = main / ".data" / "postgres"
    test_pg = worktree / ".data" / "postgres-test"
    traversed_pg = main / ".data" / "postgres-test" / ".." / "postgres"
    symlink_pg = worktree / ".data" / "postgres-test-link"
    symlink_pg.symlink_to(live_pg)
    disguised_dir = tmp_path / "alias" / ".data"
    disguised_dir.mkdir(parents=True)
    disguised_pg = disguised_dir / "postgres-test"
    disguised_pg.symlink_to(live_pg)

    rejected = [
        (f"postgresql://postgres@:5432/alphapulse_app?host={test_pg}", {}),
        (f"postgresql://postgres@:5432/alphapulse%5Fapp?host={test_pg}", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={live_pg}", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={quote(str(live_pg), safe='')}", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={traversed_pg}", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={symlink_pg}", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={disguised_pg}", {}),
        (f"postgresql://postgres@:5432/?host={test_pg}", {"PGDATABASE": "alphapulse_app"}),
        ("postgresql:///alphapulse", {"PGHOST": str(live_pg)}),
        ("postgresql:///alphapulse", {}),
        (f"postgresql://postgres@:5432/alphapulse?host={test_pg}", {"PGSERVICE": "prod"}),
        (f"postgresql://postgres@:5432/alphapulse?service=prod&host={test_pg}", {}),
    ]
    for url, env in rejected:
        with pytest.raises(ValueError):
            _validate_test_database_url(url, main_checkout=main, env=env)


def test_database_guard_allows_known_test_endpoints(tmp_path: Path) -> None:
    main, worktree = _checkout_layout(tmp_path)
    test_pg = worktree / ".data" / "postgres-test"
    allowed = [
        f"postgresql://postgres@:5432/alphapulse?host={test_pg}",
        f"postgresql+psycopg://postgres@:5432/alphapulse_gw0?host={test_pg}",
        f"postgresql://postgres@:5432/alphapulse?host={main / '.data' / 'postgres-test'}",
        f"postgresql://postgres@:5432/alphapulse?host={worktree / '.data' / 'postgres'}",
        "postgresql://alphapulse@localhost:5432/alphapulse",
    ]
    for url in allowed:
        _validate_test_database_url(url, main_checkout=main, env={})


def test_redis_guard_refuses_live_socket_and_allows_test_sockets(tmp_path: Path) -> None:
    main, worktree = _checkout_layout(tmp_path)
    live_sock = main / ".data" / "redis" / "redis.sock"
    live_sock.touch()
    symlink_sock = worktree / ".data" / "redis-test" / "redis.sock"
    symlink_sock.symlink_to(live_sock)

    rejected = [
        f"unix://{live_sock}",
        f"unix://{quote(str(live_sock), safe='')}",
        f"unix://{main / '.data' / 'redis-test' / '..' / 'redis' / 'redis.sock'}",
        f"unix://{symlink_sock}",
        "redis://10.0.0.5:6379/0",
    ]
    for url in rejected:
        with pytest.raises(ValueError):
            _validate_test_redis_url(url, main_checkout=main)

    allowed = [
        f"unix://{main / '.data' / 'redis-test' / 'redis.sock'}",
        f"unix://{worktree / '.data' / 'test-workers' / 'gw0.sock'}",
        f"unix://{worktree / '.data' / 'redis' / 'redis.sock'}",
        "redis://localhost:6379/0",
    ]
    for url in allowed:
        _validate_test_redis_url(url, main_checkout=main)


def test_preserve_logging_keeps_caplog_intact_across_setup_logging(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _preserve_logging():
        setup_logging("INFO")
    with caplog.at_level(logging.INFO):
        logging.getLogger("alphapulse.test_harness").info("preserved %s", "record")
    assert any(r.getMessage() == "preserved record" for r in caplog.records)
    root = logging.getLogger()
    assert not any(isinstance(flt, RedactingFilter) for h in root.handlers for flt in h.filters)
