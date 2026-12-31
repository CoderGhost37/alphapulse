"""Every job the worker schedules. The worker, the API and the docs all read `JOBS`.

To add a job, write `def my_job(context: JobContext) -> int` that returns the rows it changed,
then add a `Job(...)` below. Schedules are crontab lines in IST.
"""

from collections.abc import Mapping
from datetime import timedelta

from alphapulse.alerts.build import live_alerts
from alphapulse.amfi.nav_job import amfi_nav
from alphapulse.amfi.ter_job import amfi_ter
from alphapulse.daily.store import daily_calls
from alphapulse.extraction.job import extract_documents
from alphapulse.funds.metrics import fund_metrics
from alphapulse.groww.sync import groww_holdings
from alphapulse.jobs.housekeeping import heartbeat, stale_run_sweep
from alphapulse.jobs.job import Job
from alphapulse.macro.jobs import (
    macro_fred,
    macro_imf,
    macro_mospi_cpi,
    macro_mospi_gva,
    macro_mospi_iip,
    macro_mospi_wpi,
    macro_pink_sheet,
    macro_world_bank,
)
from alphapulse.news.jobs import news_rss, news_upstox
from alphapulse.picks.ingest import fund_holdings
from alphapulse.picks.plan_store import picks_plan
from alphapulse.picks.scheme_changes import fund_scheme_changes
from alphapulse.rules.evaluate import evaluate_rules
from alphapulse.scoring.backtest import backtest_sectors
from alphapulse.scoring.runs import score_sectors
from alphapulse.suggestions.build import build_suggestions
from alphapulse.tax.rules import tax_rules_recheck
from alphapulse.trendcalm.store import trendcalm
from alphapulse.upstox.bars import daily_bars
from alphapulse.upstox.catalogue import upstox_instruments
from alphapulse.upstox.fii_dii import fii_dii
from alphapulse.upstox.fundamentals import fundamentals
from alphapulse.upstox.holidays import upstox_holidays
from alphapulse.upstox.token_check import upstox_token_check

JOBS: Mapping[str, Job] = {
    job.name: job
    for job in (
        Job(
            name="heartbeat",
            description="Shows the worker is alive and can reach Postgres.",
            schedule="*/5 * * * *",
            run=heartbeat,
        ),
        Job(
            name="extract_documents",
            description="Sends each document Kushagra queued for extraction to OpenAI once, under "
            "the monthly cap, and stores the proposed themes with their checked quotes.",
            # The API wakes the worker when a document is queued. This hourly slot only picks
            # up runs left by a stopped worker.
            schedule="7 * * * *",
            run=extract_documents,
        ),
        Job(
            name="stale_run_sweep",
            description="Closes runs left running by a process that stopped mid-run.",
            schedule="*/10 * * * *",
            run=stale_run_sweep,
        ),
        Job(
            name="amfi_nav",
            description="Fetches AMFI's NAVAll.txt when it has changed, keeps the file, stores "
            "every scheme and NAV, and checks the result.",
            # The plan's evening and next-morning slots. Each run records how many schemes had
            # the day's NAV, which shows when AMFI really publishes.
            schedule="30 7,10,21,23 * * *",
            run=amfi_nav,
            catch_up=timedelta(hours=2),
        ),
        Job(
            name="amfi_ter",
            description="Fetches AMFI's scheme-wise TER workbook for each month of the last year "
            "not yet stored complete, keeps every file, stores each scheme's TER for the month "
            "and matches it to stored schemes through AMFI's scheme master.",
            # AMFI's file holds a row per scheme per day. By the 3rd the month before is whole,
            # and that month is never fetched again once stored complete.
            schedule="0 8 3 * *",
            run=amfi_ter,
            catch_up=timedelta(days=27),
        ),
        Job(
            name="fund_metrics",
            description="Works out each live scheme's 1, 3 and 5 year rolling returns from its "
            "stored NAVs, for schemes whose NAVs changed, and each window's category median.",
            # After the 23:30 and 10:30 NAV slots, which bring most of a day's NAVs.
            schedule="15 0,11 * * *",
            run=fund_metrics,
            catch_up=timedelta(hours=10),
        ),
        Job(
            name="macro_world_bank",
            description="Fetches World Bank growth, inflation and export series for India, the "
            "US, China and the world, keeping every revision.",
            # The World Bank revises these a few times a year, so weekly is plenty.
            schedule="15 6 * * 1",
            run=macro_world_bank,
            catch_up=timedelta(days=6),
        ),
        Job(
            name="macro_imf",
            description="Fetches IMF World Economic Outlook series, projections included, keeping "
            "every vintage.",
            schedule="20 6 * * 1",
            run=macro_imf,
            catch_up=timedelta(days=6),
        ),
        Job(
            name="macro_mospi_iip",
            description="Fetches MOSPI's monthly Index of Industrial Production by sector and use, "
            "keeping every revision.",
            # MOSPI releases IIP late in the month, mid-afternoon IST; a daily evening run picks
            # it up the same day.
            schedule="0 19 * * *",
            run=macro_mospi_iip,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="macro_mospi_cpi",
            description="Fetches MOSPI's monthly All India CPI on the 2024 base, the general "
            "index and year-on-year inflation, keeping every revision.",
            # Stagger the daily requests from IIP because MOSPI rate-limits each IP.
            schedule="15 19 * * *",
            run=macro_mospi_cpi,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="macro_mospi_wpi",
            description="Fetches the monthly Wholesale Price Index for all commodities on the "
            "2022-23 base, compiled by the Office of the Economic Adviser and served by MOSPI, "
            "keeping every revision.",
            # A quarter hour after CPI, to spread the requests MOSPI rate-limits by IP.
            schedule="30 19 * * *",
            run=macro_mospi_wpi,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="macro_mospi_gva",
            description="Fetches MOSPI's quarterly real GVA, at 2022-23 prices, for the eight "
            "broad sectors and the total. Every run reads every quarter of the base, because a "
            "release can revise any of them, and keeps every revision.",
            # MOSPI releases GDP at 16:00 IST. A quarter hour after WPI, to spread the requests
            # MOSPI rate-limits by IP.
            schedule="45 19 * * *",
            run=macro_mospi_gva,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="macro_pink_sheet",
            description="Fetches the World Bank Pink Sheet's monthly prices of Dubai crude, "
            "Australian coal, Japan LNG, aluminium, copper, gold, silver, urea and DAP from "
            "January 2000, with each series' definition and credit. Every run reads the whole "
            "workbook and keeps every revision.",
            # The World Bank posts each month's prices on its second business day, with a date
            # and no time, so a daily run picks them up within a day.
            schedule="0 8 * * *",
            run=macro_pink_sheet,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="macro_fred",
            description="Fetches FRED monthly averages of US rates, the dollar index, Brent and "
            "the rupee, keeping every revision.",
            # After the US close, when FRED has posted the previous day.
            schedule="0 7 * * *",
            run=macro_fred,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="upstox_token_check",
            description="Reads the Upstox Analytics Token's expiry from the token file and makes "
            "one market status read to confirm Upstox accepts it. Warns 14, 3 and 1 days before "
            "expiry and on the day, and fails when the token is expired, refused, missing or "
            "unreadable, or Upstox does not answer.",
            # Before the 07:30 and 08:00 Upstox jobs, so a dead token shows first.
            schedule="0 7 * * *",
            run=upstox_token_check,
            blocks_picks=True,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="groww_holdings",
            description="Logs in to Groww with the approval key, reads the demat's holdings and "
            "writes Groww's quantity and average price for each ISIN for the day, replacing an "
            "earlier sync that day. Sends Groww only its login and its holdings read, never an "
            "order. Fails when Groww refuses the login or does not answer.",
            # The plan's holdings sync: before the open, and after the close.
            schedule="50 8 * * *; 30 16 * * *",
            run=groww_holdings,
            blocks_picks=True,
            trading_days_only=True,
            catch_up=timedelta(hours=3),
        ),
        Job(
            name="fund_holdings",
            description="Stores each month file the mutual fund consensus build wrote: what "
            "India's diversified equity funds hold, stock by stock, with how many funds changed "
            "their holding. A file already stored writes nothing; a corrected one replaces its "
            "month. Gives each stock down to rank 35 an instrument when Upstox lists it.",
            # The build runs by hand once a month. Hourly picks it up without anyone asking.
            schedule="10 * * * *",
            run=fund_holdings,
            blocks_picks=True,
        ),
        Job(
            name="fund_scheme_changes",
            description="Stores each change file the mutual fund consensus build wrote: what "
            "every equity fund scheme did with each stock against the previous month, with its "
            "weight in both months. A file already stored writes nothing; a corrected one "
            "replaces its month.",
            schedule="20 * * * *",
            run=fund_scheme_changes,
        ),
        Job(
            name="upstox_instruments",
            description="Keeps every NSE listing and index in Upstox's public instruments file, "
            "marking those a file drops, so stocks join to Upstox keys by ISIN.",
            # Upstox rewrites the file about 05:20 IST (Last-Modified on 19 Nov 2026).
            schedule="0 8 * * *",
            run=upstox_instruments,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="upstox_holidays",
            description="Loads NSE's holidays and special sessions for each year in Upstox's "
            "holiday list, unless a list Kushagra imported holds that year. Settlement holidays "
            "on which NSE trades are skipped.",
            # Before the session. Upstox adds next year's list some time in December.
            schedule="30 7 * * *",
            run=upstox_holidays,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="daily_bars",
            description="Keeps daily bars from 2000 for the Nifty 500 index, the Market strip's "
            "Nifty 50 headline index, the current Nifty 500 members, watched names, tracked "
            "ETFs, held names and the fund picks down to rank 35. A target with no bars is "
            "backfilled; one with bars reads from its latest stored day, and reads its whole "
            "history again if Upstox's close for that day has changed.",
            # Upstox posts a session's bars the next morning: 20 Nov 2026's were missing at
            # 01:26 IST and there by 13:20, 23 Nov's missing at 01:51 and there by 14:40. Every
            # hour, holidays included, so a close lands within the hour it is posted. Until then
            # a run asks Upstox only for the Nifty 500.
            schedule="0 * * * *",
            run=daily_bars,
            blocks_picks=True,
            catch_up=timedelta(days=4),
        ),
        Job(
            name="trendcalm",
            description="Works out each trend rule, Trend 20 and Midcap Trend 20, once each "
            "session's closes are stored for 95% of its stocks: publishes a review that is "
            "due, from the stored members of the one before, fills an open review's entry "
            "prices once its trade session is stored, and stores the record, a fresh walk "
            "over all history. Does nothing for a rule that has a run for the latest whole "
            "session. A rule that fails does not stop the other; the run then fails with its "
            "error.",
            # A few minutes after daily_bars, so a close that lands is used within the hour.
            schedule="12 * * * *",
            run=trendcalm,
        ),
        Job(
            name="rules",
            description="Evaluates every enabled rule on the stored daily bars of each name in "
            "its scope, from the later of the day the rule was saved and the day the name came "
            "into scope, and stores an event with every input for each session a rule fires "
            "on. Fires once per condition, then waits for the condition to clear and for the "
            "rule's cooldown.",
            # The previous session's bars arrive by the afternoon, so 16:30 sees them, and 17:30
            # catches a late post. A session already evaluated never fires again.
            schedule="30 16,17 * * mon-fri",
            run=evaluate_rules,
            trading_days_only=True,
            catch_up=timedelta(days=4),
        ),
        Job(
            name="suggestions",
            description="Builds a suggestion for each new rule event, for a job whose latest run "
            "failed and for an Upstox token 14, 3 or 1 days before its expiry and on the day, "
            "and an alert for each of today's stop-met sales, holdings near Today's exit and "
            "top buys that wait for a slot, read from the stored Today day; delivers each to "
            "the in-app inbox. A source that already has a suggestion adds nothing. With the "
            "Telegram bot set up, copies each open suggestion of the last day there; with the "
            "Grok Bot webhook set up, sends it each urgent alert, and from 16:00 IST the "
            "day's other alerts in one digest.",
            # Every five minutes, so an evening's events and a failed run reach the inbox soon
            # after they are stored.
            schedule="*/5 * * * *",
            run=build_suggestions,
        ),
        Job(
            name="live_alerts",
            description="While the market is open, the feed is live and Groww has synced "
            "that day, reads the feed's latest quote of each holding from Redis, asking no "
            "broker, and writes an alert for one 8% or more from the previous close or at a "
            "circuit limit, once a stock and day, unless a split, bonus or demerger is ex that "
            "day. Then sends Telegram's copies and Grok Bot's urgent alerts.",
            # Every minute, so a big move is sent within about a minute. The calendar says which
            # days trade and when, so these hours and days also hold a weekend or an evening
            # special session, such as Muhurat trading.
            schedule="* 9-23 * * *",
            run=live_alerts,
            trading_days_only=True,
        ),
        Job(
            name="picks_plan",
            description="Builds the month's fund picks plan from Groww's holdings once Groww has "
            "synced since the previous trading session and every pick and holding has a close: "
            "the day's actions, their share counts, estimated charges and the tax of the sales, "
            "stored as they are. Builds again for a new month, and for a corrected file or rule "
            "only while no step is ticked or done in Groww. Otherwise writes nothing.",
            # Every ten minutes, so a plan follows soon after a new month, a Groww sync or a
            # close lands. A run with nothing to build reads and writes nothing else.
            schedule="*/10 * * * *",
            run=picks_plan,
        ),
        Job(
            name="daily_calls",
            description="Builds Today's calls for the trading day once, when Groww has synced "
            "that morning and the previous session's closes are stored: what to sell, trim, "
            "buy and hold from each stock's Trend 20 rank and price trend, sized from his "
            "Groww holdings and the money earlier sales freed. Never rebuilds a stored day, so "
            "the day's orders do not move. Otherwise writes nothing.",
            # From Groww's morning sync to the close; `daily.store.BUILD_GRACE` lets the 15:30 run
            # build, and nothing builds later.
            # A run with the day stored, or still waiting, reads a few rows and writes nothing.
            schedule="50 8 * * *; */10 9-14 * * *; 0,10,20,30 15 * * *",
            run=daily_calls,
            trading_days_only=True,
        ),
        Job(
            name="fii_dii",
            description="Keeps FIIs' and DIIs' daily buying and selling in the cash market, in "
            "crore, from Upstox, with every revision. Asks only while the latest session's "
            "figure is missing; the first run backfills from 1 Apr 2026.",
            # The plan's 19:00 slot, and 08:00 the next morning for a figure posted late. A run
            # that already has the latest session sends nothing.
            schedule="0 8,19 * * *",
            run=fii_dii,
            catch_up=timedelta(hours=12),
        ),
        Job(
            name="fundamentals",
            description="Keeps every statement line Upstox sends for the current Nifty 500 "
            "members: the quarterly income statement each week; the yearly income statement, "
            "balance sheet and cash flow, with their line items and EPS, when a new year is due "
            "and every 13 weeks; and the quarterly shareholding once a newer quarter has ended. "
            "Consolidated, and standalone too when consolidated has no periods or has stopped. "
            "Upstox sends only the latest 4 periods, so each value is kept as first seen and a "
            "restated one adds a row.",
            # Weekly, as the plan says. Results land through the quarter, and a rerun that finds
            # nothing new writes nothing.
            schedule="30 6 * * sun",
            run=fundamentals,
            catch_up=timedelta(days=6),
        ),
        Job(
            name="news_upstox",
            description="Fetches Upstox's news of the last 7 days for every name held, on the "
            "watchlist, in research, candidate or watchlist state, or among the fund picks down "
            "to rank 35, 30 names to a request, and "
            "keeps each item's heading, summary and link as sent, never the article. Items "
            "older than 90 days are dropped.",
            # The plan's cadence: every 30 minutes in market hours, hourly otherwise. Upstox
            # sends only each name's latest 3 items, so frequent reads keep the older ones.
            schedule="0 * * * *; 30 9-15 * * mon-fri",
            run=news_upstox,
        ),
        Job(
            name="news_rss",
            description="Reads the official RSS feeds of SEBI, RBI (press releases and "
            "notifications) and PIB (press releases), keeping each item's heading, summary and "
            "link as sent, never the page it links to. Items older than 90 days are dropped.",
            # Hourly, as the plan says, a quarter past so it does not share a slot with Upstox.
            schedule="15 * * * *",
            run=news_rss,
        ),
        Job(
            name="score_sectors",
            description="Takes the month's research run: every built sector factor with robust "
            "Z-scores across sectors and the weighted composite. Writes nothing once a run "
            "exists in the IST month.",
            # Weekday names, because APScheduler numbers weekdays from Monday.
            schedule="30 9 * * sat,sun",
            run=score_sectors,
        ),
        Job(
            name="backtest_sectors",
            description="Backtests the sector model: factors 3 to 6 read again at each past month "
            "end with today's Nifty 500 members, sectors ranked by composite, and the top third's "
            "return over the next 3 and 6 months against the bottom third's. Writes nothing once "
            "a backtest exists in the IST month, or when it comes out unchanged.",
            # An hour after score_sectors, so the month's research run comes first.
            schedule="30 10 * * sat,sun",
            run=backtest_sectors,
        ),
        Job(
            name="tax_rules_recheck",
            description="Marks every tax rule as due for its yearly re-check against the Income "
            "Tax Department's pages, and logs it. A rule stays in use while due; reseeding it "
            "with a newer verified-on date clears it.",
            # A new financial year, and any Finance Act, starts on 1 April.
            schedule="0 9 1 4 *",
            run=tax_rules_recheck,
            catch_up=timedelta(days=31),
        ),
    )
}
