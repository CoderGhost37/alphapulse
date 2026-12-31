# Architecture

This guide describes the parts of AlphaPulse and how they connect. For what the app does, read [the overview](OVERVIEW.md). For how the app runs on the VPS, read [the deployment guide](DEPLOYMENT.md).

## The repo

| Path | What it holds |
|---|---|
| `backend/` | The Python 3.12 package `alphapulse`, managed with uv. |
| `backend/migrations/` | The Alembic migrations, numbered `0001` onward. |
| `backend/tests/` | The pytest suite, which runs against a real Postgres and a real Redis. |
| `frontend/` | The web app in Vite, React and TypeScript, managed with bun. |
| `docs/` | These guides, the two plans, the brand tokens and the findings of each spike. |
| `deploy/systemd/` | The user units that run the app on the VPS, and their env templates. |
| `scripts/` | `scripts/dev-db` and `scripts/dev-redis` for local work, and `scripts/smoke-documents` for the Compose check. |
| `spikes/` | Trial code outside the package. `spikes/mf-consensus/` builds the month files that the fund picks read. |
| `compose.yaml`, `compose.vps.yaml` | The dev stack for the Mac, and the overlay for a VPS that runs Docker. |

## Three processes

`backend/src/alphapulse/processes.py` registers the long-running processes in `PROCESSES`. The command line and Compose follow that list. The systemd units in `deploy/systemd/` are written by hand to match it.

| Process | Code | What it does | Secrets it reads |
|---|---|---|---|
| `api` | `backend/src/alphapulse/api.py` | Serves the HTTP API to the frontend. | No broker secret and no API key. |
| `worker` | `backend/src/alphapulse/worker.py` | Runs every scheduled job, and each run that the API requested. | Every broker secret and API key. |
| `feed` | `backend/src/alphapulse/feed.py` | Holds one Upstox market data socket and writes live quotes. | Only the read-only Upstox token. |

Under Compose, each of the three also reads the database password. The split is a security boundary. The process that faces the browser holds no secret, so a bug in a route cannot leak a broker login.

The same file also defines the one-shot commands, such as `alphapulse job run` and `alphapulse auth set-password`. Their bodies are in `backend/src/alphapulse/commands.py`.

## Three stores

- **Postgres is the system of record.** Every fact the app keeps is a row there.
- **Redis holds only the live quotes, the day's circuit limits and the feed's status.** Nothing in Redis is saved. A restart loses the quotes, which the feed's next snapshot brings back, and the day's circuit limits, which the feed then reads again after an hour. `backend/src/alphapulse/live.py` names every Redis key. Only `feed` writes them, and the api reads them through `LiveReader`.
- **The raw store keeps every downloaded and uploaded file on disk by content hash.** `backend/src/alphapulse/raw_store.py` writes a file under `RAW_DATA_DIR` and records it in the `raw_artifact` table. The worker writes downloads there, and the api and the one-shot commands write uploads.

## How data moves

**Scheduled data.** A job in the worker fetches from a source, keeps the file in the raw store, and writes rows to Postgres. The api reads Postgres and the frontend shows the result. Most screens compute what they show when a request reads it, and store nothing derived.

**Live quotes.** The feed subscribes to the followed names on one Upstox socket: the indices, his open lots, the watchlist, and every stock of the newest day of Today's calls with his gold and silver ETFs, read again every 30 seconds. `backend/src/alphapulse/upstox/market_feed.py` opens the socket and `backend/src/alphapulse/upstox/feed_wire.py` decodes its frames. The feed writes each name's latest quote to Redis. The api relays the quotes to the browser as server-sent events on `GET /api/live`. A stream opens only with a live login, and while open it reads the login and the portfolio unlock again every second, before it sends anything. When the unlock ends, by its 12 hours or by a lock in another tab, the stream sends a last snapshot without his holdings and ends; when the login ends, it ends. Every snapshot carries `book_visible`. When it is false, or when any route answers 423, the page marks the portfolio locked before it asks the api anything, so the gates take down every screen that shows it, and the app shell drops what the query cache holds. The shell also does this at the unlock's own end, by the device's clock, which it checks every second and when the page or its window comes back, so an api that cannot be reached does not keep the portfolio on screen. A screen with no live stream learns of an earlier lock from the login state, which the shell reads every minute and when the page or its window comes back. The feed also stores closed minute candles for watchlist names and checks live stop rules.

**Circuit limits.** The socket does not carry them, so `backend/src/alphapulse/circuits.py` reads them from Upstox's full quote route, inside the feed and through the client's rate limiter. One request names every followed share and ETF. The first is just after the open; another is made only for a newly followed name or a price within 1% of a limit, and never within 15 minutes of the last attempt (60 after a 429 or when no answer came, as in a timeout). A count refuses a 26th request in a day, however long the session. The count, the next allowed time and the limits are in Redis. They are written before each request with the 60-minute wait, which only an answer from Upstox other than a 429 shortens, so a feed that restarts or dies in a request asks for nothing early. Redis itself saves nothing, so the feed starts each day's record before the open and takes a record missing in market hours as lost: it waits 60 minutes, and counts every attempt the day so far had room for as made. So after Redis restarts in market hours, or when the feed first runs that day in market hours, no circuit limit is told for an hour. The feed marks a quote that is exactly at a limit of the same day, and the page alerts on the mark.

**Live prices on the page.** `useLiveView` in `frontend/src/api/live.ts` gives Today and Holdings the quotes with the time and whether the market is open by the stored calendar, every 2.5 seconds whether or not anything arrived. A live feed that says nothing for 30 seconds in market hours is a hung connection: the page stops calling it live and opens a new stream, at most once a minute. `frontend/src/lib/livePortfolio.ts` works out live values and gains, and `frontend/src/lib/liveAlerts.ts` finds the big moves. A live price is set against a stored close only when NSE's previous close, sent with the quote, is within 0.5% of that close; when it is missing or further off, `sameBasis` in `frontend/src/lib/shownPrice.ts` says no, and there is no verdict, change, live value or fall. Nothing live is stored or sent back.

**Fund picks.** The monthly build in `spikes/mf-consensus/` writes one month file per month into `out/` under the directory that `MF_CONSENSUS_DIR` names. The hourly `fund_holdings` job stores each file. `backend/src/alphapulse/picks/read.py` runs every query, and `backend/src/alphapulse/picks/method.py` applies the rule as pure functions. `GET /api/picks` serves the list and `GET /api/picks/today` serves the actions for his holdings. The `picks_plan` job stores the month's actions as a plan once Groww has synced since the last session and every stock has a price. `backend/src/alphapulse/picks/plan.py` assembles the plan as pure functions, `backend/src/alphapulse/picks/plan_store.py` builds it, reads it and ticks its steps, `backend/src/alphapulse/tax/plan.py` estimates the tax of its sales together, and `backend/src/alphapulse/picks/charges.py` estimates the charges. `GET /api/picks/today` then serves the stored plan, and the live actions only until a plan exists. `PUT /api/picks/plan/{plan_id}/lines/{isin}/placed` ticks a step as placed. `POST /api/picks/plan/rebuild` builds a new plan from today's holdings and the money he says is waiting in Groww, which the job never replaces within its month.

**Mutual fund folios.** `POST /api/cas/imports`, behind the portfolio lock, takes a CAMS and KFintech Detailed CAS and its password as a form that `http_body.memory_form` reads in memory, because Starlette's own form parser spools a large file to disk. `backend/src/alphapulse/cas/statement.py` hands both to `backend/src/alphapulse/cas/_casparser_child.py` on a pipe and takes its answer from a memory file. The child runs casparser under the same limits as the PDFium child and answers the statement with the PAN, names, contact details, nominees and row descriptions dropped; a description survives only as an event code, a casparser warning only as a warning code with numbers, and a scheme keeps an ISIN only when its heading printed one. `backend/src/alphapulse/cas/importer.py` then works a scheme at a time in a savepoint: it reuses a folio account whose AMC names the same fund house (`cas/amcs.py`), matches the stored AMFI scheme by the printed ISIN and checks its plan, option and AMC, blocks a scheme whose stored rows inside the statement's period are missing from it, turns the unit rows into `transaction` rows with `source = cas` and a hash of each row as `source_ref`, rebuilds the lots, and keeps the scheme only when the lots end at the statement's closing units. Each import is a `cas_import` row; its `details` also lists the folio holdings it reconciled (account id and AMFI code) and, for each blocked scheme, the folio accounts it may be and its AMFI code when it could be named. `?check=true` rolls everything back and returns a digest of the plan; an import sent with it is refused with 409 when the plan computed against the book now differs. `alphapulse cas import` does the same from the command line.

**Fund conviction.** The same build writes a second file per month, with what each scheme did with each stock against the month before. The hourly `fund_scheme_changes` job in `backend/src/alphapulse/picks/scheme_changes.py` stores it. `backend/src/alphapulse/picks/conviction.py` holds the rule for which stocks fund managers kept buying, as pure functions. Neither module imports the other, so conviction never changes a pick or an action. `GET /api/picks/conviction` serves the list.

**Today's daily calls.** `backend/src/alphapulse/daily/rule.py` holds the rule, Today v2 since 25 Dec 2026 (`docs/TODAY-V2.md`), as constants and pure functions over frozen dataclasses: the inputs, the market regime from a `Market`, the calls (`Buy`, `Sell`, `Hold` and `NoCall`, and `Trim` only to read days built before v2), the slots and sizing of a `Day`, the freed money from Groww's count changes, and each order's progress against Groww's latest count: its state and the shares filled. `backend/src/alphapulse/daily/store.py` does the reading and writing through the readers other parts use: the Trend 20 board from `trendcalm/` with the pool's breadth over its 50-day averages, the Nifty 500 and India VIX from `index_bar`, Groww's book, the closes and average true ranges, his lots through `trendcalm.store.own_lots` and `rule.own_view`, the fund ranks, and the splits and demergers through `picks.plan_store.split_days`. The `daily_calls` job builds one `daily_day` row a trading day, once, under an advisory lock, after Groww's full sync that morning and the last session's closes; the row holds the `Day` and its pool, hedge and Groww counts as JSON through a pydantic `TypeAdapter`, so its money stays exact; every field v2 added has a default, so a day stored before it still reads, with its `rule_version` 1. `GET /api/today` in `backend/src/alphapulse/today_api.py`, behind the portfolio lock, reads the day with its market regime, each call's exit line and long-term dates, each order's state and its shares filled and left, what changed since the day before, whether today's session has closed and when it closes, or why the day waits. `useClosing` in `frontend/src/api/today.ts` keeps one timer per closing time, shared by Today, the Overview's Next steps and the Strategies hub's Daily calls tab, and re-renders them at it. `uv run alphapulse today build` runs the job by hand.

**Positions.** `GET /api/positions` in `backend/src/alphapulse/positions_api.py`, behind the portfolio lock, reads the feed's quotes and status through `LiveReader` and hands them to `backend/src/alphapulse/positions/read.py`, which reads each holding of Groww's latest sync with Portfolio's book (`holdings.valuation.portfolio`), the newest stored Today day (`daily.store.today`), the Nifty 50 and Nifty 500 from `index_bar` through `overview.twin.index_twin`, the lot terms through `holdings.lots.term_of`, and the tax of selling each holding alone and all together through `tax.plan.sell_all_tax`. A quote counts only for a trade on a later day than the stored close, in the market hours of today's session or the one before and not later than now (five seconds are allowed for two clocks), whose previous close is within 0.5% of the stored close; it is `live` while the feed is live and the session open. The call and the stop line are the stored day's, never worked again. A holding whose count, lots and price are not on one basis has its figures withheld with why, found from the actions on file, a quote whose previous close does not match, and stored closes that differ from those a Today day of the last 30 sessions used; so do shares allotted in a demerger until their price and Groww's count are from after it. The read is one REPEATABLE READ transaction. Nothing is stored. The page polls every 30 seconds in a session and every 5 minutes outside one.

**Trend 20.** The package, the tables, the job and the routes keep the name of the rule this one replaced on 28 Nov 2026, Trend and Calm. The hourly `trendcalm` job in `backend/src/alphapulse/trendcalm/store.py` waits until a session's closes are stored for 95% of today's Nifty 500 members. It reads their day bars as a stream into one array per stock, cleans the closes, and runs the rule in `backend/src/alphapulse/trendcalm/rule.py` as pure functions. It fills an open review's entry prices once its trade session is whole, publishes a due review to `trendcalm_review` from a whole signal session and the stored members of the review before, and commits them on its own sessions on `context.engine` before it stores the record from `backend/src/alphapulse/trendcalm/backtest.py` as one `trendcalm_run` per rule fingerprint and session. `GET /api/trendcalm` serves the rule, the latest review and the record, and names no holding. `POST /api/trendcalm/advice`, behind the portfolio lock, reads his Groww holdings and the budget he states and returns what to do. For a stock that left the list and that he holds, `store.own_lots` reads his open lots from the ledger when they account for exactly the shares Groww shows, and `rule.own_view` says which shares to sell now and which to keep until they are long-term, oldest first as a demat sells them.

**The rules the Trend 20 engine runs.** `rule.RULES` is a table of `RuleSpec` rows: a key, a name, the slice of the traded-value order the rule picks from (`skip`, `size`, and a ceiling as a share of the eligible) and its first review. `trend20` and `midcap20` are its two rows, and every function that reads a pool, a name or a wording takes the spec. `trendcalm_review` and `trendcalm_run` carry the rule's key in `rule`, each unique per rule, and every query in `store.py` filters by it. The job reads the bars and measures once (`store.market`) and runs each rule on its own (`store.take`): a rule that raises is logged, the others still run, and the run then fails with `RuleFailedError` so System shows it. `GET /api/trendcalm?rule=<key>` and the `rule` field of the advice body pick the rule, `trend20` when left out, and a key that names no rule is a 404. The page also returns the pool's words, the ISINs the other rule's latest review holds too, and the notes of `backend/src/alphapulse/trendcalm/research.py`, which holds what the council found about each rule and feeds its caveats. `backend/src/alphapulse/trendcalm/oil.py` works out Brent in rupees against a year earlier from FRED's `DCOILBRENTEU` and `DEXINUS` as last revised (`store.oil_reading`), for the note on the Trend 20 page. The Overview card and Trend 20 Today read `trend20` only.

**Overview.** `GET /api/overview`, behind the portfolio lock, serves every card of the Overview page from one request. `backend/src/alphapulse/overview/read.py` gathers each card through the readers the other screens use: Portfolio's book, the plan (for the stated cash, which the page no longer shows), the realised report, the stored tax rules and the Trend 20 store. `backend/src/alphapulse/overview/twin.py` and `backend/src/alphapulse/overview/figures.py` work out the index twin, the allowance and the shares as pure functions. Nothing is stored, and a card that fails carries its reason while the others still show. The Next steps card is not in this route: the page reads it from `GET /api/today`.

**Mutual funds.** `backend/src/alphapulse/funds/advice/rule.py` holds the fund rule as constants and pure functions: the goals, the index registry, the roles and their tests, the verdicts and when to act. `backend/src/alphapulse/funds/categories.py` gives every stored AMFI category text one SEBI category key, joining the 2017 names and the 2026 ones, and a text it does not know gets none, so its funds are withheld. `backend/src/alphapulse/funds/advice/read.py` reads each scheme's NAV at the last 61 month ends, the TER month's AMFI TERs and the tax classes, and for his folio lots prices candidate sales with the sell preview in `backend/src/alphapulse/tax/preview.py` (today, the days the cost can change, and for each such day a split whose later part the preview prices after the earlier one with `after`, counting the earlier part in its year), with one cache of each year's realised sales; the rule picks the cheapest. `backend/src/alphapulse/cas/status.py` reads the latest `cas_import` by statement end, then import order, for each held folio scheme, and a holding the latest import did not confirm (blocked, unlisted in a folio it covers, as the import's `details.folios` records them by account and `details.folio_numbers` by AMC and folio number, for an account made later, or with CAS rows, or with units changed since) is withheld before the rule runs anything unit-specific. Every leg of the sale each verdict plans is worked in verdict order and added to that cache before the next is previewed, so the allowance is shared with his shares and between the sales. `GET /api/mutual-funds/shortlists` serves the lists and names no holding. `GET /api/mutual-funds/advice` reads in one REPEATABLE READ transaction, so a CAS import cannot land between its reads. It, `PUT /api/mutual-funds/goals/{bucket}` and `PUT /api/mutual-funds/holdings/{account_id}/{amfi_code}/bucket` sit behind the portfolio lock. Only his goals (`fund_goal`) and the goal he picks for a held scheme (`fund_bucket_choice`) are stored; everything else is worked out when read.

**Suggestions.** The `rules` job and the feed's live stops store a rule event each time a rule fires. The `suggestions` job turns each new rule event and each data-health finding into one suggestion. It also builds one fund picks digest for each month file and wording, once Groww has synced within 3 days. `backend/src/alphapulse/suggestions/channels.py` delivers it to the in-app inbox and, when `wants_telegram` picks it, to Telegram. `backend/src/alphapulse/telegram.py` is the only module that talks to Telegram.

**Alerts.** `backend/src/alphapulse/alerts/` writes each alert once as a suggestion of kind `alert`, keyed `alert:<type>:<IST day>:<ISIN>`. The `suggestions` job reads today's stored `daily_day` for a stop met, a holding near the exit and a strong buy waiting for a slot; it never works a call out again. The `live_alerts` job reads the feed's quotes from Redis through `LiveReader` each minute of the session for a big move or a circuit limit, so it asks no broker for anything, and it sees only the holdings the feed follows. It raises nothing unless the stored calendar has the market open, the feed's status is live and Groww synced that day, because quotes stay in Redis when the feed stops. Only the `suggestions` job sends Grok Bot's digest, and it waits for an alert the other job is sending on Telegram, so the digest goes out whole. Just before each send, a channel reads the alert's state and the channel choices again, and Grok Bot's retries read the choices before every try; an alert of no known type is sent nowhere outside the inbox. Both jobs then deliver: Telegram as above, and Grok Bot through `backend/src/alphapulse/grok.py`, the only module that talks to Grok Bot, with each post signed. Kushagra's channel choices per alert type are the `alert_channels` row of `user_settings`.

## One list for each kind of thing

The codebase keeps one list per kind of thing, and other code reads the list. To add a thing, add it to its list.

| List | Where | Who reads it |
|---|---|---|
| `PROCESSES` | `backend/src/alphapulse/processes.py` | The command line, Compose and the docs. `backend/tests/test_processes.py` checks Compose and the docs. Nothing checks the systemd units. |
| `JOBS` | `backend/src/alphapulse/jobs/registry.py` | The worker's scheduler, the API and the System tab. |
| `OPEN_ROUTERS`, `PORTFOLIO_ROUTERS` | `backend/src/alphapulse/api.py` | `create_app`, which gives each group its dependencies. |
| `Settings` | `backend/src/alphapulse/settings.py` | Every module that needs configuration. |
| Every enum | `backend/src/alphapulse/models/enums.py` | The models, and the CHECK constraints that `Base` builds from them. |
| `ENTRIES` | `frontend/src/screens/registry.ts` | The router, the sidebar, the tab bars and the Advanced tab. |
| `METRICS` | `backend/src/alphapulse/companies/metrics.py` | The company comparison, and the metric sets in `backend/src/alphapulse/companies/sets/`, one YAML file per sector plus `default.yaml`. `backend/tests/test_company_sets.py` checks them. |
| `REDACTION_RULES` | `backend/src/alphapulse/logs.py` | The log filter that redacts secret shapes. |
| The Redis keys | `backend/src/alphapulse/live.py` | The feed and the api. |

## The API

The Backtesting screen combines four login-protected research reads. `GET /api/backtesting/funds` reconstructs the fund selection tests from disclosure and market tables in one consistent database snapshot. Trend 20, the sector backtest and recorded research runs use their existing endpoints. The print layout contains only the report.

The api is FastAPI. Each area has one module named `<area>_api.py` in `backend/src/alphapulse/`. A module exports one router, or two when the area has both open and portfolio routes. Every route in those modules is under `/api/`.

Every router except the login router is in exactly one of two groups in `backend/src/alphapulse/api.py`:

- A router in `OPEN_ROUTERS` needs a login.
- A router in `PORTFOLIO_ROUTERS` also needs the portfolio unlock. Without the unlock, the api answers 423.

The login router in `backend/src/alphapulse/auth_api.py` is in neither group. Its state, login and logout routes work without a login, and so does `GET /healthz`, which says whether the database answers.

An open route that could name a holding takes `BookVisible` from `backend/src/alphapulse/auth_api.py` and leaves the holding out while the portfolio is locked.

`backend/src/alphapulse/auth.py` holds the login. One password, kept as a scrypt hash in Postgres, opens a session that lasts 30 days from its last use. An unlock lasts 12 hours on one browser. Every request other than a GET, HEAD or OPTIONS, the login included, must carry the header `X-AlphaPulse-CSRF: 1`, or the api answers 403. The login and the unlock each count failures per source address and refuse an address after five wrong tries in 15 minutes.

## Jobs

A job is a function `def my_job(context: JobContext) -> int`. It returns the rows it changed and is safe to rerun. `backend/src/alphapulse/jobs/job.py` defines `Job` and `JobContext`.

- A schedule is a crontab line read in IST. Several lines joined by `"; "` run at every slot of any line.
- `backend/src/alphapulse/jobs/runner.py` runs each job under a Postgres advisory lock and records the run in `job_run`. A run is `succeeded` exactly when the work on its own session committed. A job that commits part way on `context.engine` can leave committed work behind a failed run.
- The Run now button on the System tab calls `POST /api/jobs/{name}/runs`, which writes a pending `job_run`. The worker looks for pending runs every `JOB_POLL_SECONDS`. With no worker running, the request waits.
- A job with `trading_days_only` skips a day that is not a session. A job with `catch_up` runs the latest slot that the worker missed while it was down, if the slot is inside that window and `JOB_CATCH_UP` is on.
- A job with `blocks_picks` leaves the fund picks wrong or stale while it fails, so its failure reaches Telegram.

`uv run alphapulse job run <name>` runs one job now in its own process, under the same lock.

## The database

Models subclass `Base` from `backend/src/alphapulse/db.py` and live in `backend/src/alphapulse/models/`, one module per group.

| Module | Group |
|---|---|
| `reference.py` | Instruments, schemes, accounts and the market calendar. |
| `prices.py` | Price bars, index bars and NAVs. |
| `ledger.py` | Transactions, lots, cash flows, holding snapshots, corporate actions and CAS imports. |
| `tax.py` | Tax rules, the tax profile, scheme tax classes and exit loads. |
| `rules.py` | The watchlist, rules, rule events, suggestions and notifications. |
| `picks.py` | Fund months and the stocks in each, what each scheme did with each stock month on month, and the monthly plan with its lines. |
| `daily.py` | One trading day's calls for Today, built once. |
| `trendcalm.py` | The trend rules' published reviews and stored runs, each under its rule's key. |
| `ops.py` | Job runs, raw artifacts, provider logins, the audit log, user settings, the AMFI fetch records, and the login and portfolio lock tables. |
| `funds.py` | TER files and fund metrics. |
| `macro.py` | Macro series, FII and DII flows and index valuation. |
| `research.py` | Statements, shareholding, filed corporate actions, auditor concerns, candidates and theses, research reports, and news items. |
| `universe.py`, `scoring.py`, `themes.py`, `documents.py`, `extraction.py` | The rest of the research funnel: sectors and index membership, research runs, themes, the Sources library and extraction runs. |

`Base` sets the conventions once:

- A `datetime` column is `timestamptz`.
- A `StrEnum` column is text with a CHECK that lists its values.
- A `dict[str, Any]` column is `JSONB`.
- Every constraint gets a stable name, so Alembic autogenerate gives the same diff each time.

`backend/src/alphapulse/db.py` also defines the column types `Money`, `Price`, `Quantity`, `Crore` and `Usd`. Each is an exact `Numeric` with a fixed precision and scale.

## The backend packages

Each package under `backend/src/alphapulse/` owns one area. A package's `*_api.py` module at the top level holds its routes.

| Package | Area |
|---|---|
| `trendcalm/` | The Trend 20 engine and the rules it runs (Trend 20 and Midcap Trend 20), their records, what the research found, the oil note, and the job that publishes their reviews. |
| `daily/` | Today's daily calls: the rule as pure functions, and the store and job that build one day's calls. |
| `overview/` | The Overview page's cards: the Nifty 50 index twin, the allowance and the shares as pure functions, and their queries. |
| `picks/` | The recommendation method, the fund conviction rule, their queries, the ingest of both month files, the monthly plan and its estimated charges, and the Telegram digest. |
| `suggestions/` | Building suggestions, the data-health findings, the reminders for manual inputs, and the channels. |
| `alerts/` | The alerts on holdings and Today buys: what each found, the pure rules that raise them, their words, and the channel choices per type. |
| `rules/` | The rule engine as a pure state machine, its conditions, evidence and live stops. |
| `holdings/` | Groww's view of the demat, the day change and the valuation. |
| `positions/` | The position tracker: each Groww holding against its lots, the index, Today's stop line and call, and the tax of selling it. |
| `ledger/`, `lots/` | Transactions and corporate actions as entered, and the FIFO tax lots folded from them. |
| `tax/` | The tax rules with their sources, the sell preview, the tax of a plan's sales together, loss set-off and exit loads. |
| `groww/` | `client.py` and `sync.py` are the holdings sync. `trade_file.py` and `trade_import.py` import the trade export that Kushagra uploads. |
| `cas/` | The CAS reader's child process, the parent that checks its answer, and the import of mutual fund folios into the ledger. |
| `upstox/` | Every Upstox read: instruments, bars, holidays, statements, corporate actions, flows, news and the market feed. |
| `amfi/` | NAVs, the NAV history backfill and TER files. |
| `funds/` | The fund explorer: categories, rolling returns and metrics; `funds/advice/` holds the mutual fund rule and what it reads. |
| `macro/` | The World Bank, IMF, MOSPI, Pink Sheet and FRED series. |
| `news/` | Upstox news and the official RSS feeds. |
| `instruments/`, `corporate_actions/`, `watchlist/` | Listings, tracked ETFs, splits and bonuses, and the watchlist. |
| `maths/` | Indicators and XIRR as pure functions. |
| `jobs/` | The job type, the registry, the runner and the run ledger. |
| `documents/`, `extraction/`, `themes/`, `reports/` | The Sources library, the OpenAI extraction, themes and research reports. |
| `universe/`, `scoring/`, `screen/`, `companies/`, `candidates/`, `dossier/`, `valuation/` | The research funnel: the Nifty 500, sector scoring, the screen, company comparison, the candidate board, the Dossier and index valuation. |

Four parts of the backend have a hard edge:

- `backend/src/alphapulse/groww/client.py` is the only way to Groww. Its transport sends the login and the holdings read and refuses every other URL.
- `backend/src/alphapulse/extraction/` is the only code that calls OpenAI.
- `backend/src/alphapulse/documents/_pdfium_child.py` is the only module that imports pypdfium2. PDFium parses untrusted files in native code, so it runs in a child process with limits. Read a PDF with `pdf_text.read_pdf`.
- `backend/src/alphapulse/cas/_casparser_child.py` is the only module that imports casparser, which loads PDFium too. It runs under the same limits, set by `backend/src/alphapulse/documents/sandbox.py`. Read a CAS with `cas.statement.read_cas`.

## Time

Code that reads the time takes a `Clock` from `backend/src/alphapulse/clock.py`, and tests pass a fixed one. The database stores UTC. Market dates, sessions and schedules are IST, through `alphapulse.clock.IST`. `backend/src/alphapulse/market_calendar.py` answers calendar questions as pure functions of the days loaded from the database.

The feed is one state machine that only `Feed.step()` advances. Its time comes only from the clock, so a test steps the feed and never sleeps.

## The frontend

| Path | What it holds |
|---|---|
| `frontend/src/screens/registry.ts` | Every screen, once. A sidebar screen, a sidebar entry with tabs, or an advanced screen. |
| `frontend/src/router.tsx` | The routes, built from the registry. An entry with `locked: true` goes behind `PortfolioGate`. |
| `frontend/src/shell/` | The app shell: the sidebar, the tab bars, `PortfolioGate` and `PortfolioOnly`. |
| `frontend/src/screens/` | One component per screen and its cards. `TodayScreen.tsx` is Today, which reads `GET /api/today` through `frontend/src/api/today.ts` and words every sentence in `frontend/src/screens/todaySentences.ts`; the Overview's Next steps card reads the same query. `frontend/src/screens/pickSentences.ts` words what the Fund picks plan says of a stock, for Trend 20 Today, and `frontend/src/screens/mutualFundSentences.ts` every word of the Mutual funds page, and `frontend/src/screens/positionSentences.ts` every word of Portfolio's Positions tab (`PositionsScreen.tsx`). `TrendTodayScreen.tsx` is Trend 20 Today, which reads the Trend 20 advice and the Fund picks plan's actions and stores nothing, with its base look in `TrendTodayBase.module.css`; it shares the budget, the day and the lead line with `TrendCalmScreen.tsx` through `trendCalmShared.ts`. `TrendCalmScreen.tsx` shows one trend rule, named by its `rule` prop: the Trend 20 entry renders it as it is, and the Midcap Trend 20 entry with `midcap20`. Its query keys carry the rule. `StrategiesScreen.tsx` is the Strategies hub, one component per tab, each its live signals beside its backtest results from the routes the full pages read; `strategySentences.ts` holds each strategy's description, which Backtesting's comparison table shares, and the daily calls' offline backtest figures, which Today's method line shares. |
| `frontend/src/api/` | One module per API area. `frontend/src/api/client.ts` is the typed client. |
| `frontend/src/api/schema.d.ts`, `frontend/src/api/openapi.json` | Generated from the API by `bun run gen:api`. |
| `frontend/src/api/live.ts` | The server-sent events stream of live quotes. |
| `frontend/src/components/` | Shared components. `frontend/src/components/ui/` holds the shadcn/ui primitives. |
| `frontend/src/lib/format.ts` | The only way to show money, quantities, percentages and IST times. |

The browser talks only to its own origin. The Vite dev server and the production proxy both forward `/api` to the api, so there is no CORS setup. The client sends the CSRF header on every request, sends the browser to the login screen on a 401, and reads the lock state again on a 423.

The frontend imports `docs/brand/tokens.css` directly and styles with CSS modules. `docs/brand/design-system.md` is the approved design system.

Money stays a string from the API to the screen. `Change` in `frontend/src/components/Change.tsx` is the only component that shows a gain or a loss.

## Tests

The backend suite needs `DATABASE_URL` and `REDIS_URL` and runs against a real Postgres and a real Redis. Several tests guard the structure, so read the failure before you change the test:

| Test | What it keeps true |
|---|---|
| `backend/tests/test_no_order_code.py` | No order method, SDK class or REST path exists anywhere in the repo. |
| `backend/tests/test_auth_api.py` | Every route needs a login except the four it names, every portfolio route is named, and so is every open route that reads the lock. |
| `backend/tests/test_portfolio_lock.py` | The lock hides every portfolio route. |
| `backend/tests/test_db.py` | Models and migrations build the same columns, constraints and indexes. |
| `backend/tests/test_schema.py` | Every `Numeric` column is exact and every timestamp has a zone. |
| `backend/tests/test_processes.py` | `compose.yaml` runs each process, `compose.vps.yaml` mounts each secret only into the process that may read it, and the development guide names each command. |
| `backend/tests/test_docs.py` | Every repo path that a guide names exists, and `AGENTS.md` links every guide. |
| `backend/tests/test_logs.py` | The log filter redacts each known secret shape. |
