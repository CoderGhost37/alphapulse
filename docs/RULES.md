# Rules

Every rule of the codebase, with its reason and the check that enforces it. A rule with no check listed depends on you.

When a check fails, fix the code. Do not weaken the check. Some checks keep a list, such as the portfolio routes, and you add a new thing to that list on purpose.

## Orders

- **No order code.** The app sends suggestions and Kushagra places every order himself. `backend/tests/test_no_order_code.py` fails on any broker order method, SDK class or REST path. Do not weaken it.
- **Reach Groww only through `backend/src/alphapulse/groww/client.py`.** Groww's access token can place orders, so the client's transport sends the login and the holdings read and refuses every other URL. Never add the Groww SDK or another Groww URL.

## Data sources

- **No scraping.** Read only the sources in [the data sources guide](DATA-SOURCES.md): broker APIs under their terms, AMFI's public files, official RSS feeds, files that Kushagra uploads, and the monthly portfolio files that each AMC publishes on its own website.
- **Do not work around a block.** When a site refuses the server or shows a bot check, the file becomes a manual upload.
- **Never type holiday dates from memory.** Load them from a source with `import_holiday_list` or `alphapulse calendar import`.

## Secrets

- **Secrets never go in the repo, in `.env` or in a log.** gitleaks scans every commit, in CI and in the pre-commit hook.
- **Each process reads only the secrets it needs.** The worker reads the broker secrets, the API keys and the Grok Bot signing secret. The feed reads only the read-only Upstox token. The api reads none. `backend/tests/test_processes.py` checks what each Compose service mounts.
- **Log with the standard `logging` module.** `alphapulse.logs` redacts known secret shapes. For a new shape, add a row to `REDACTION_RULES` and a case to `backend/tests/test_logs.py`.
- **Ask for a secret with the `request_secret` tool.** Never ask for one in chat.

## AI

- **OpenAI is the only AI provider.**
- **Only `backend/src/alphapulse/extraction/` calls OpenAI.** It sends only documents that Kushagra marked as safe to send, and only under the monthly cap.

## The portfolio

- **A route that returns Kushagra's book goes in a `PORTFOLIO_ROUTERS` router.** The book is his holdings, their quantities and values, his trades, gains and tax, and what to do about a holding. `backend/tests/test_auth_api.py` names every portfolio route, and `backend/tests/test_portfolio_lock.py` tests the lock.
- **An open route that could name a holding takes `BookVisible`.** The route leaves the holding out while the portfolio is locked.
- **In the frontend, a screen that shows the portfolio is `locked: true` in `frontend/src/screens/registry.ts`.** The router then puts the screen behind `PortfolioGate`. Wrap a part of an open screen that reads a portfolio route in `PortfolioOnly`.

## Money and numbers

- **Money is `decimal.Decimal` in Python and `Numeric` in Postgres. It is never a float.**
- **Type a model column as `Mapped[Money]`, `Mapped[Price]`, `Mapped[Quantity]`, `Mapped[Crore]` or `Mapped[Usd]` from `alphapulse.db`.** Never use a bare `Decimal`. `Crore` is INR crore exactly as a source states it, up to 24 decimal places. `Usd` is US dollars paid to a provider such as OpenAI. `backend/tests/test_schema.py` fails on a `Numeric` column with no precision and scale.
- **Send money to the frontend as a string.** In the frontend, money never goes through a JS number.
- **Show money, quantities, percentages and IST times only through `frontend/src/lib/format.ts`.**
- **Show a gain or a loss only through the `Change` component.**

## Time

- **Store timestamps as UTC `timestamptz`.** Ruff's DTZ rules reject a naive datetime.
- **Market dates, sessions and schedules are IST.** Use `alphapulse.clock.IST`.
- **Code that reads the time takes an `alphapulse.clock.Clock`.** Tests pass a fixed clock. Never patch time and never sleep long.

## The database

- **Models subclass `alphapulse.db.Base`.** They live in `backend/src/alphapulse/models/`, one module per group.
- **An enum column is a `StrEnum` from `backend/src/alphapulse/models/enums.py`.** `Base` stores it as text with a CHECK, so a new value needs a migration.
- **Write by hand the migration step for a CHECK that you add to or change on an existing table.** Autogenerate misses it. `backend/tests/test_db.py` fails if models and migrations build different columns, constraints or indexes.

## Structure

- **Read configuration only through `Settings`.** Add a field to `backend/src/alphapulse/settings.py` for a new setting. Each field reads the env var of the same name.
- **Add a thing to its list.** A process goes in `PROCESSES`, a job in `JOBS`, a router in `OPEN_ROUTERS` or `PORTFOLIO_ROUTERS`, and a screen in `frontend/src/screens/registry.ts`. [The architecture guide](ARCHITECTURE.md) has the full table.
- **Change the recommendation rule only in `backend/src/alphapulse/picks/method.py`.**
- **Change the Trend 20 rule only in `backend/src/alphapulse/trendcalm/rule.py`.** Its constants feed the fingerprint, the page's words and its exact rule. Each rule the engine runs is one `RuleSpec` row of `RULES` there, and a rule differs from Trend 20 only by its row. `test_trendcalm_rule.py` pins `trend20`'s fingerprint, so a change that moves it is seen. A change publishes the next review under a new fingerprint from the stored members; it never recomputes a stored review. A change to the shape of a stored member, as when Trend 20 replaced Trend and Calm in migration 0056, needs a migration that says what happens to the stored reviews.
- **Change Today's daily calls rule only in `backend/src/alphapulse/daily/rule.py`.** Its constants sit at the top, and `backend/tests/test_daily_rule.py` covers each verb, the market gate, the slots and the sizing. A change to the rule needs a backtest after costs and tax beside the current one, recorded in `docs/TODAY-V2.md` or a guide after it. A stored `daily_day` keeps the calls it was built with, and a change shows from the next day's build.
- **Change the fund conviction rule only in `backend/src/alphapulse/picks/conviction.py`.** It stays apart from `method.py`, so it never changes an action.
- **Change the mutual fund rule only in `backend/src/alphapulse/funds/advice/rule.py`.** Its constants and pure functions give every shortlist, verdict and timing; nothing derived is stored, so a change shows at once. A category text gets its SEBI key only in `backend/src/alphapulse/funds/categories.py`, and `backend/tests/test_fund_sebi_categories.py` lists every text stored in the deployed database.
- **Size no fund sale on units the latest CAS import did not confirm.** A folio holding the latest import blocked, or one with CAS rows it does not list, is withheld before anything unit-specific is worked out; the import records what it reconciled and blocked in `cas_import.details`, and `cas/status.py` reads it. `backend/tests/test_cas_import.py` and `backend/tests/test_mutual_funds_api.py` check both ends.
- **In the frontend, word the Mutual funds page only in `frontend/src/screens/mutualFundSentences.ts`.** Take the rule's numbers from the API, not from the words.
- **In the frontend, word Today only in `frontend/src/screens/todaySentences.ts`.** The offline backtest's figures and limits, which the Strategies hub also shows, live only in `frontend/src/screens/strategySentences.ts`. Take the rule's numbers, such as the slots, the buy and hold ranks and the sector cap, from the API, not from the words.
- **In the frontend, word Portfolio's Positions tab only in `frontend/src/screens/positionSentences.ts`.** It shows Today's call and stop line as the API sends them from the stored day; a live price never changes either.
- **In the frontend, word a fund picks action only in `frontend/src/screens/pickSentences.ts`.** The compiler names each sentence that must handle a new action or sizing kind.
- **Word the Telegram digest only in `backend/src/alphapulse/picks/digest.py`.** When you change its words, raise `DIGEST_WORDING` in `backend/src/alphapulse/picks/message.py`, which sends the current month again.
- **Name a Redis key only in `backend/src/alphapulse/live.py`.** Only `feed` writes those keys. Read them through `LiveReader`.
- **Talk to Telegram only through `backend/src/alphapulse/telegram.py`.**
- **Talk to Grok Bot only through `backend/src/alphapulse/grok.py`.** It signs every post and never logs the URL, the secret or the body.
- **Read a PDF only with `pdf_text.read_pdf`.** Only `backend/src/alphapulse/documents/_pdfium_child.py` imports pypdfium2, which Ruff's TID251 rule enforces.
- **Read a CAS only with `cas.statement.read_cas`.** Only `backend/src/alphapulse/cas/_casparser_child.py` imports casparser, which Ruff's TID251 rule enforces. The statement and its password go to the child on a pipe and are never written to disk, the raw store, a log, an error, an argument or an audit row. `backend/tests/test_cas_api.py` and `backend/tests/test_cas_statement.py` check where the password goes. casparser's warnings and the rows' descriptions can quote the file, so they leave the child only as fixed codes with numbers, and the parent logs nothing the child wrote; `backend/tests/test_cas_child.py` and `backend/tests/test_cas_statement.py` check it.
- **Read an upload that must not touch disk with `http_body.memory_form` or `http_body.raw_body`.** FastAPI's `UploadFile` spools a large file to a temporary file.
- **Import `docs/brand/tokens.css` directly in the frontend.** Do not copy the tokens.
- **Do not edit `frontend/src/api/schema.d.ts` or `frontend/src/api/openapi.json`.** They are generated. After a backend route change, run `bun run gen:api` and commit the result.

## Jobs

- **A job is safe to rerun and returns the rows it changed.**
- **A job's schedule is a crontab line in IST.**

## Tests, comments and docs

- **Tests assert behavior that a caller can see.** They do not assert internals.
- **Write a comment only for a why that the code cannot show.**
- **Update `PROGRESS.md` in the PR that changes what it says.** The same holds for each guide in `docs/`.

## Work on the VPS

- **Stay inside the checkout and your worktree.** Scratch files go in `.data/`, which is gitignored. Install nothing outside the project without asking.
- **Never run `scripts/dev-db stop` in the main checkout.** The deployed app's Postgres runs on that data directory.
- **Stop only your own processes.** Other builders run `alphapulse api` and Vite on the same machine. Match your worktree path before you kill a process.
- **Tests and builders never touch the database `alphapulse_app`.**
