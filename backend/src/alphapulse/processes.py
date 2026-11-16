import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from alphapulse import api, feed, worker
from alphapulse.logs import setup_logging
from alphapulse.settings import Settings


@dataclass(frozen=True)
class Process:
    name: str
    summary: str
    run: Callable[[Settings], None]


PROCESSES: dict[str, Process] = {
    p.name: p
    for p in (
        Process("api", "HTTP API and UI. Holds no broker secrets.", api.run),
        Process("worker", "Scheduler and jobs. The only process that reads secrets.", worker.run),
        Process("feed", "Live market data feed for the watchlist.", feed.run),
    )
}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="alphapulse")
    commands = parser.add_subparsers(dest="process", required=True)
    for process in PROCESSES.values():
        commands.add_parser(process.name, help=process.summary)
    args = parser.parse_args(argv)

    settings = Settings()
    setup_logging(settings.log_level)
    PROCESSES[args.process].run(settings)
