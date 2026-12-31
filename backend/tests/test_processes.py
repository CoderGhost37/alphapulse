import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from conftest import host_limit
from redis import Redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.jobs.ledger import request_run
from alphapulse.live import LiveReader
from alphapulse.models import JobRun
from alphapulse.models.enums import JobStatus
from alphapulse.processes import PROCESSES

REPO = Path(__file__).resolve().parents[2]
CLI = str(Path(sys.executable).parent / "alphapulse")


class ComposeLoader(yaml.SafeLoader):
    pass


ComposeLoader.add_constructor("!reset", lambda loader, node: None)


def compose_services(filename: str) -> dict[str, dict[str, Any]]:
    text = (REPO / filename).read_text()
    services: dict[str, dict[str, Any]] = yaml.load(text, ComposeLoader)["services"]  # noqa: S506
    return services


def test_compose_runs_each_process_as_a_service_of_the_same_name() -> None:
    commands = {
        name: service["command"]
        for name, service in compose_services("compose.yaml").items()
        if service.get("command", [""])[0] == "alphapulse"
    }
    assert commands == {name: ["alphapulse", name] for name in PROCESSES}


def test_api_can_store_uploaded_raw_files() -> None:
    api = compose_services("compose.yaml")["api"]
    assert "raw-data:/data/raw" in api["volumes"]
    assert "raw-data:/data/raw:ro" not in api["volumes"]


def test_docs_list_the_command_for_each_process() -> None:
    docs = (REPO / "docs" / "DEVELOPMENT.md").read_text()
    assert [name for name in PROCESSES if f"uv run alphapulse {name}" not in docs] == []


def test_only_the_worker_mounts_broker_secrets_and_api_keys_and_the_feed_only_upstox() -> None:
    services = compose_services("compose.vps.yaml")
    mounting = {
        name: set(service.get("secrets", [])) - {"db_password"}
        for name, service in services.items()
        if set(service.get("secrets", [])) - {"db_password"}
    }
    assert mounting == {
        "worker": {
            "broker",
            "fred_api_key",
            "openai_api_key",
            "upstox_analytics_token",
            "groww_totp_token",
            "groww_totp_secret",
            "telegram_bot_token",
            "grok_webhook_secret",
        },
        "feed": {"upstox_analytics_token"},
    }
    assert services["feed"]["environment"]["UPSTOX_ANALYTICS_TOKEN_FILE"] == (
        "/run/secrets/upstox_analytics_token"
    )


def test_the_login_cookie_needs_https_on_the_vps_only() -> None:
    dev = compose_services("compose.yaml")["api"]["environment"]
    vps = compose_services("compose.vps.yaml")["api"]["environment"]

    assert (dev["AUTH_COOKIE_SECURE"], vps["AUTH_COOKIE_SECURE"]) == ("false", "true")
    assert vps["DATABASE_PASSWORD_FILE"] == "/run/secrets/db_password"


def test_feed_without_a_login_halts_and_clears_its_status_on_sigterm(
    engine: Engine, redis: Redis
) -> None:
    env = {k: v for k, v in os.environ.items() if k != "UPSTOX_ANALYTICS_TOKEN_FILE"}
    with subprocess.Popen([CLI, "feed"], stderr=subprocess.PIPE, text=True, env=env) as feed:
        assert feed.stderr is not None
        assert "feed started" in feed.stderr.readline()
        deadline = time.monotonic() + host_limit(10)
        while (status := LiveReader(redis).status()) is None:
            assert time.monotonic() < deadline, "no feed status"
            time.sleep(0.1)
        assert status.phase.model_dump()["phase"] == "halted"

        feed.send_signal(signal.SIGTERM)
        assert feed.wait(timeout=host_limit(10)) == 0
        assert "feed stopped" in feed.stderr.read()
    assert LiveReader(redis).status() is None


def test_worker_runs_a_requested_job_and_stops_on_sigterm(clean_ops: Engine) -> None:
    env = {**os.environ, "JOB_POLL_SECONDS": "0.2", "JOB_CATCH_UP": "false"}
    with subprocess.Popen([CLI, "worker"], stderr=subprocess.PIPE, text=True, env=env) as worker:
        assert worker.stderr is not None
        assert "worker started" in worker.stderr.readline()
        with Session(clean_ops) as session:
            run_id = request_run(session, "heartbeat", datetime.now(UTC))
            session.commit()

        deadline = time.monotonic() + host_limit(10)
        while (status := run_status(clean_ops, run_id)) is not JobStatus.SUCCEEDED:
            assert time.monotonic() < deadline, f"request still {status}"
            time.sleep(0.1)

        worker.send_signal(signal.SIGTERM)
        assert worker.wait(timeout=host_limit(10)) == 0
        assert "worker stopped" in worker.stderr.read()


def run_status(engine: Engine, run_id: int) -> JobStatus | None:
    with Session(engine) as session:
        return session.scalar(select(JobRun.status).where(JobRun.id == run_id))
