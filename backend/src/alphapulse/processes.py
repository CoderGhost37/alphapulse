import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from alphapulse import api, commands, feed, worker
from alphapulse.jobs.registry import JOBS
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
    subcommands = parser.add_subparsers(dest="command", required=True)
    for process in PROCESSES.values():
        subcommands.add_parser(process.name, help=process.summary)

    job = subcommands.add_parser("job", help="Work with registered jobs.")
    job_run = job.add_subparsers(dest="action", required=True).add_parser(
        "run", help="Run a job now in this process, under its lock. Exits 1 unless it succeeds."
    )
    job_run.add_argument("name", choices=sorted(JOBS))

    calendar = subcommands.add_parser("calendar", help="Work with the market calendar.")
    calendar_import = calendar.add_subparsers(dest="action", required=True).add_parser(
        "import",
        help="Load a year's full holiday list from a CSV with the header "
        "date,description,opens,closes. Times are IST; leave them blank for a holiday.",
    )
    calendar_import.add_argument("--year", type=int, required=True)
    calendar_import.add_argument("file", type=Path)

    args = parser.parse_args(argv)
    settings = Settings()
    setup_logging(settings.log_level)
    if args.command in PROCESSES:
        PROCESSES[args.command].run(settings)
    elif args.command == "job":
        sys.exit(commands.run_job(settings, args.name))
    else:
        try:
            sys.exit(commands.import_calendar(settings, args.year, args.file))
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
