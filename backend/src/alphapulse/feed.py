import logging

from alphapulse.settings import Settings

log = logging.getLogger(__name__)


def run(settings: Settings) -> None:
    log.info("feed is not built yet; exiting")
