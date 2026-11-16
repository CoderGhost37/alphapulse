import logging
import signal
import threading

from alphapulse.settings import Settings

log = logging.getLogger(__name__)


def run(settings: Settings) -> None:
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    log.info("worker started; no jobs are registered yet")
    stop.wait()
    log.info("worker stopped")
