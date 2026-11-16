import signal
import subprocess
import sys
from pathlib import Path

CLI = str(Path(sys.executable).parent / "alphapulse")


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
