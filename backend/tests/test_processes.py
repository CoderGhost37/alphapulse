import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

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


def test_docs_list_the_command_for_each_process() -> None:
    docs = (REPO / "CLAUDE.md").read_text()
    assert [name for name in PROCESSES if f"uv run alphapulse {name}" not in docs] == []


def test_only_the_worker_mounts_broker_secrets() -> None:
    mounting = {
        name
        for name, service in compose_services("compose.vps.yaml").items()
        if "broker" in service.get("secrets", [])
    }
    assert mounting == {"worker"}


def test_feed_stub_exits_cleanly() -> None:
    result = subprocess.run([CLI, "feed"], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0
    assert "feed is not built yet" in result.stderr


def test_worker_idles_until_sigterm() -> None:
    with subprocess.Popen([CLI, "worker"], stderr=subprocess.PIPE, text=True) as worker:
        assert worker.stderr is not None
        assert "worker started" in worker.stderr.readline()
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(timeout=10) == 0
        assert "worker stopped" in worker.stderr.read()
