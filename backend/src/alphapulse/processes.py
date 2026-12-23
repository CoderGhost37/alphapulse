import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from alphapulse import commands
from alphapulse.amfi.backfill import Scope
from alphapulse.clock import IST, utc_now
from alphapulse.instruments import tracking
from alphapulse.jobs.registry import JOBS
from alphapulse.logs import setup_logging
from alphapulse.models.enums import AssetClass
from alphapulse.settings import Settings


@dataclass(frozen=True)
class Process:
    name: str
    summary: str
    run: Callable[[Settings], None]


# Each process imports its own module when it starts, so a command such as `alphapulse auth`
# does not pay for importing the API, which is half of its start-up.
def _api(settings: Settings) -> None:
    from alphapulse import api

    api.run(settings)


def _worker(settings: Settings) -> None:
    from alphapulse import worker

    worker.run(settings)


def _feed(settings: Settings) -> None:
    from alphapulse import feed

    feed.run(settings)


PROCESSES: dict[str, Process] = {
    p.name: p
    for p in (
        Process("api", "HTTP API and UI. Holds no broker secrets.", _api),
        Process("worker", "Scheduler and jobs. Reads broker secrets and API keys.", _worker),
        Process(
            "feed",
            "Live quotes for held and watched names. Reads only the Upstox token.",
            _feed,
        ),
    )
}


def _plan_cash(text: str) -> Decimal:
    try:
        return commands.plan_cash(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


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

    amfi = subcommands.add_parser("amfi", help="Work with AMFI mutual fund data.")
    amfi_backfill = amfi.add_subparsers(dest="action", required=True).add_parser(
        "backfill",
        help="Fetch NAV history for one AMC in windows of at most 90 days, spaced by "
        "AMFI_HISTORY_DELAY_SECONDS. Rerun to resume; finished windows are not fetched again.",
    )
    amfi_backfill.add_argument(
        "--amc-id", type=int, required=True, help="The AMC's `mf` id on AMFI's download form."
    )
    amfi_backfill.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    amfi_backfill.add_argument(
        "--to", dest="end", type=date.fromisoformat, help="Defaults to yesterday in IST."
    )
    amfi_backfill.add_argument(
        "--scheme",
        dest="schemes",
        type=int,
        action="append",
        default=[],
        help="Store only this scheme code's NAVs. Repeat for more. Omit to store every scheme.",
    )

    universe = subcommands.add_parser("universe", help="Work with the research universe.")
    universe_actions = universe.add_subparsers(dest="action", required=True)
    universe_import = universe_actions.add_parser(
        "import",
        help="Load an index constituent CSV from niftyindices.com, as downloaded. Files must be "
        "loaded in date order; each closes the membership of names it no longer lists.",
    )
    universe_import.add_argument(
        "--as-of", type=date.fromisoformat, required=True, help="The date the file describes."
    )
    universe_import.add_argument("--index", default="NIFTY 500", help="Defaults to NIFTY 500.")
    universe_import.add_argument("file", type=Path)
    universe_caps = universe_actions.add_parser(
        "caps",
        help="Load AMFI's market-cap list XLSX, as downloaded. The period comes from its title. "
        "A list for an older period is kept as history; a repeat changes nothing.",
    )
    universe_caps.add_argument("file", type=Path)

    corporate_actions = subcommands.add_parser(
        "corporate-actions", help="Work with bonuses and splits older than Upstox's feed."
    )
    actions_import = corporate_actions.add_subparsers(dest="action", required=True).add_parser(
        "import",
        help="Load NSE's corporate actions CSV for equities, as downloaded from nseindia.com. "
        "Stores each bonus and split for an instrument AlphaPulse keeps, unless Upstox or an "
        "earlier file already states it, and prints every line it could not read or match.",
    )
    actions_import.add_argument("file", type=Path)

    trades = subcommands.add_parser("trades", help="Work with the ledger's broker trades.")
    trades_import = trades.add_subparsers(dest="action", required=True).add_parser(
        "import",
        help="Load Groww's stocks trade export XLSX, as downloaded. An instrument's trades are "
        "stored only when every export kept so far accounts for the whole quantity in Groww's "
        "latest holdings sync; the rest are named with the reason. Rerunning adds nothing.",
    )
    trades_import.add_argument(
        "--check",
        action="store_true",
        help="Print what would be imported and skipped, and write nothing.",
    )
    trades_import.add_argument("file", type=Path)

    cas = subcommands.add_parser("cas", help="Work with a mutual fund CAS.")
    cas_import = cas.add_subparsers(dest="action", required=True).add_parser(
        "import",
        help="Load a CAMS and KFintech Detailed CAS PDF, as it arrived by email. Asks for the "
        "password you chose at a hidden prompt. A scheme's rows are stored only when its lots "
        "then end at the statement's closing units; the rest are listed with every reason. "
        "Rerunning, or loading a statement that overlaps an earlier one, adds nothing twice.",
    )
    cas_import.add_argument(
        "--check",
        action="store_true",
        help="Print what would be imported and blocked, and write nothing.",
    )
    cas_import.add_argument(
        "--password-stdin",
        action="store_true",
        help="For scripts: read the password as one line of piped standard input. Refused at a "
        "terminal.",
    )
    cas_import.add_argument("file", type=Path)

    market = subcommands.add_parser("market", help="Work with market-wide data.")
    nifty_pe = market.add_subparsers(dest="dataset", required=True).add_parser(
        "nifty-pe", help="Work with an index's P/E, P/B and dividend yield history."
    )
    nifty_pe_import = nifty_pe.add_subparsers(dest="action", required=True).add_parser(
        "import",
        help="Load P/E, P/B and Div Yield CSVs downloaded by hand from niftyindices.com "
        "(Reports, Historical Data), one year per file. Overlapping files are fine; a day "
        "stored with other values takes the later file's. Lines that cannot be read are listed.",
    )
    nifty_pe_import.add_argument("--index", default="NIFTY 50", help="Defaults to NIFTY 50.")
    nifty_pe_import.add_argument("files", type=Path, nargs="+")

    backtest = subcommands.add_parser("backtest", help="Check the funnel's models on the past.")
    backtest.add_subparsers(dest="action", required=True).add_parser(
        "sectors",
        help="Backtest the sector model now: factors 3 to 6 at every past month end, and the "
        "top third's return over 3 and 6 months against the bottom third's. Takes minutes. "
        "Writes nothing when it comes out the same as the latest backtest.",
    )

    upstox = subcommands.add_parser("upstox", help="Work with the read-only Upstox connection.")
    upstox.add_subparsers(dest="action", required=True).add_parser(
        "check",
        help="Prove the Upstox login with one market status read, then show the instruments "
        "catalogue and how many Nifty 500 members it lists. Exits 1 unless both are in place.",
    )

    picks = subcommands.add_parser("picks", help="Work with the fund picks.")
    rebuild_plan = picks.add_subparsers(dest="action", required=True).add_parser(
        "rebuild-plan",
        help="Build a new monthly plan from today's Groww holdings, whatever the state of the "
        "current one, when Groww has synced since the previous trading session and every pick "
        "and holding has a close. Ticks stay on the old plan. Exits 1 unless a plan is built.",
    )
    rebuild_plan.add_argument(
        "--cash",
        type=_plan_cash,
        help="Rupees waiting in Groww, copied from Available to invest, such as 54000. The plan "
        "counts it with your stocks, and the job will not replace that plan within its month. "
        "Without it the plan counts your stocks only.",
    )

    today = subcommands.add_parser("today", help="Work with Today's daily calls.")
    today.add_subparsers(dest="action", required=True).add_parser(
        "build",
        help="Build today's calls now, as a run of the daily_calls job: only once Groww has "
        "synced today and the previous session's closes are stored, and never over a stored "
        "day. Exits 1 when it waits.",
    )

    telegram = subcommands.add_parser("telegram", help="Work with the Telegram bot.")
    telegram.add_subparsers(dest="action", required=True).add_parser(
        "test",
        help="Send one test message from the bot to Kushagra's chat. Exits 1 unless Telegram "
        "takes it.",
    )

    auth = subcommands.add_parser("auth", help="Work with the single-user login.")
    auth_actions = auth.add_subparsers(dest="action", required=True)
    set_password = auth_actions.add_parser(
        "set-password",
        help="Set the login password, typed twice at a hidden prompt. Ends every session.",
    )
    set_portfolio_lock = auth_actions.add_parser(
        "set-portfolio-lock",
        help="Set the portfolio password, typed twice at a hidden prompt. From then on Today, "
        "Portfolio and Alerts ask for it on top of the login. Ends every unlock.",
    )
    for sets_password in (set_password, set_portfolio_lock):
        sets_password.add_argument(
            "--from-stdin",
            action="store_true",
            help="For CI and scripts: read one line from piped standard input. Refused at a "
            "terminal.",
        )
    auth_actions.add_parser(
        "clear-portfolio-lock",
        help="Remove the portfolio lock, so anyone who logs in sees the portfolio again.",
    )
    auth_actions.add_parser(
        "status",
        help="Say whether a password and a portfolio lock are set, and how many sessions and "
        "unlocks are live.",
    )

    tax = subcommands.add_parser("tax", help="Work with capital-gains tax data.")
    tax_actions = tax.add_subparsers(dest="action", required=True)
    tax_actions.add_parser(
        "seed-rules",
        help="Write the tax rules in alphapulse.tax.rules, each with its source, to the database. "
        "Rerunning writes nothing unless a rule changed.",
    )
    tax_actions.add_parser(
        "classify-schemes",
        help="Store each AMFI scheme's tax class from its SEBI category now, as amfi_nav does.",
    )

    instruments = subcommands.add_parser(
        "instruments", help="Work with the instruments the daily bars job fetches."
    )
    instrument_actions = instruments.add_subparsers(dest="action", required=True)
    track = instrument_actions.add_parser(
        "track",
        help="Track a fund unit Upstox lists as a gold or silver ETF, so the daily bars job "
        "fetches it. Upstox does not say which ETFs hold gold or silver, so give the class.",
    )
    track.add_argument("isin")
    track.add_argument(
        "--asset-class",
        required=True,
        type=AssetClass,
        choices=tracking.TRACKABLE,
        metavar="{gold,silver}",
    )
    untrack = instrument_actions.add_parser(
        "untrack", help="Stop tracking an ETF. Its asset class and stored bars stay."
    )
    untrack.add_argument("isin")

    args = parser.parse_args(argv)
    settings = Settings()
    setup_logging(settings.log_level)
    if args.command in PROCESSES:
        PROCESSES[args.command].run(settings)
    elif args.command == "job":
        sys.exit(commands.run_job(settings, args.name))
    elif args.command == "amfi":
        end = args.end or utc_now().astimezone(IST).date() - timedelta(days=1)
        if end < args.start:
            parser.error(f"--to {end} is before --from {args.start}")
        scope = Scope(args.amc_id, args.start, end, tuple(args.schemes))
        sys.exit(commands.backfill_history(settings, scope))
    elif args.command == "backtest":
        sys.exit(commands.backtest_sectors(settings))
    elif args.command == "auth":
        if args.action == "status":
            sys.exit(commands.auth_status(settings))
        if args.action == "clear-portfolio-lock":
            sys.exit(commands.clear_portfolio_lock(settings))
        if args.action == "set-portfolio-lock":
            sys.exit(commands.set_portfolio_lock(settings, from_stdin=args.from_stdin))
        sys.exit(commands.set_password(settings, from_stdin=args.from_stdin))
    elif args.command == "tax":
        if args.action == "seed-rules":
            sys.exit(commands.seed_tax_rules(settings))
        sys.exit(commands.classify_schemes(settings))
    elif args.command == "instruments":
        if args.action == "track":
            sys.exit(commands.track_etf(settings, args.isin, args.asset_class))
        sys.exit(commands.untrack_etf(settings, args.isin))
    elif args.command == "upstox":
        sys.exit(commands.upstox_check(settings))
    elif args.command == "telegram":
        sys.exit(commands.telegram_test(settings))
    elif args.command == "today":
        sys.exit(commands.build_today(settings))
    elif args.command == "picks":
        sys.exit(commands.rebuild_plan(settings, cash=args.cash))
    elif args.command == "corporate-actions":
        try:
            sys.exit(commands.import_corporate_actions(settings, args.file))
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
    elif args.command == "trades":
        try:
            sys.exit(commands.import_trade_export(settings, args.file, check_only=args.check))
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
    elif args.command == "cas":
        try:
            sys.exit(
                commands.import_cas(
                    settings, args.file, check_only=args.check, password_stdin=args.password_stdin
                )
            )
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
    elif args.command == "market":
        sys.exit(commands.import_nifty_pe(settings, args.index.strip().upper(), args.files))
    elif args.command == "universe":
        try:
            if args.action == "caps":
                sys.exit(commands.import_cap_list(settings, args.file))
            sys.exit(commands.import_universe(settings, args.index, args.as_of, args.file))
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
    else:
        try:
            sys.exit(commands.import_calendar(settings, args.year, args.file))
        except (OSError, ValueError) as error:
            parser.error(f"{args.file}: {error}")
