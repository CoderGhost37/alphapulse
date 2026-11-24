# AlphaPulse

A private, single-user dashboard for Indian stocks, mutual funds, and gold and silver ETFs.
`docs/plan-fable.md` is the design contract. Read it before you start a build-order item.
`PROGRESS.md` says what is built, what is next and how work is done. Read it first in a new thread, and update it in the PR that changes it.

## Layout

- `backend/` is the Python 3.12 package `alphapulse`, managed with uv.
- `backend/src/alphapulse/api.py` puts every router in `OPEN_ROUTERS`, which need a login, or `PORTFOLIO_ROUTERS`, which also need the portfolio unlock. `tests/test_auth_api.py` names every portfolio route and `tests/test_portfolio_lock.py` tests the lock.
- `backend/src/alphapulse/processes.py` registers the long-running processes `api`, `worker` and `feed`. Compose, the commands below and the docs follow it. `tests/test_processes.py` checks that they agree.
- `backend/src/alphapulse/jobs/registry.py` lists every scheduled job in `JOBS`. The worker and the API read it.
- `backend/src/alphapulse/settings.py` holds every setting in one typed `Settings` model, read from env vars of the same name.
- `backend/migrations/` holds Alembic migrations. Models subclass `alphapulse.db.Base` and live in `backend/src/alphapulse/models/`, one module per plan group, with every enum in `models/enums.py`.
- `backend/src/alphapulse/companies/` compares companies within a sector: `metrics.METRICS` is every Tier A metric, `sets/` has one YAML metric set per sector plus `default.yaml`, and `tests/test_company_sets.py` checks them.
- `backend/src/alphapulse/suggestions/channels.py` sends each suggestion: the in-app inbox, and Telegram through `alphapulse/telegram.py`, the only module that talks to Telegram.
- `backend/src/alphapulse/picks/` is the recommendation method: `method.py` holds the whole rule as pure functions (the 25 fund picks, their weights, and the action for each holding), `ingest.py` loads each month file the fund consensus build writes, `read.py` holds every query and `digest.py` words the Telegram digest. Change the rule only in `method.py`.
- `backend/src/alphapulse/picks/conviction.py` is the fund conviction rule (which stocks fund managers kept buying), pure and apart from `method.py`, so it never changes an action. Change that rule only there.
- `picks/scheme_changes.py` is the `fund_scheme_changes` job: it loads each `fund-scheme-changes-<month>.json` the fund consensus build writes, one row per compared scheme and stock with its status and both weights.
- `backend/src/alphapulse/live.py` names every Redis key: each followed name's latest quote, its channel and the feed's status. Only `feed` writes them; read them through `LiveReader`.
- `backend/src/alphapulse/feed.py` is the feed process, one state machine advanced by `Feed.step()`. `upstox/market_feed.py` opens the Upstox socket and `upstox/feed_wire.py` decodes its frames.
- `backend/src/alphapulse/groww/` is everything Groww: `client.py` and `sync.py` are the holdings sync, and `trade_file.py` and `trade_import.py` import the stocks trade export Kushagra uploads, which sends Groww nothing.
- `backend/src/alphapulse/documents/` is the Sources library. Only `_pdfium_child.py` imports pypdfium2, which Ruff enforces. Read PDFs with `pdf_text.read_pdf`.
- `frontend/` is Vite, React and TypeScript, managed with bun. It imports `docs/brand/tokens.css` directly. Do not copy the tokens.
- `frontend/src/screens/registry.ts` lists every screen once, as a sidebar screen, a sidebar entry with tabs, or an advanced screen kept outside the sidebar. The router, the sidebar, the tab bars and Settings, Advanced all read it. Add a screen there, with `locked: true` when it shows the portfolio, so the router puts it behind `PortfolioGate`.
- `frontend/src/screens/pickSentences.ts` words every fund picks action. Add an action or a sizing kind there, and the compiler names each sentence that must handle it.
- Show money, quantities, percentages and IST times only through `frontend/src/lib/format.ts`. Show gains and losses only through the `Change` component. Money stays a string in the frontend and never goes through a JS number.
- `frontend/src/api/schema.d.ts` and `openapi.json` are generated. After a backend route change run `bun run gen:api` and commit the result.
- `compose.yaml` is the dev stack for the Mac. `compose.vps.yaml` overlays it for the VPS.
- `scripts/dev-db` runs a local Postgres from a pip package, with no Docker. `scripts/dev-redis` runs a local Redis on a socket in `.data/redis`.
- `deploy/systemd/` holds the user units that run the app on the VPS (Postgres, api, worker, web) and their env templates. PROGRESS says how to update them.

## Commands

Run backend commands in `backend/` and frontend commands in `frontend/`.

- Local database: `eval "$(../scripts/dev-db)"` starts Postgres in `.data/postgres` and exports `DATABASE_URL`. `../scripts/dev-db stop` stops it.
- Local Redis: `eval "$(../scripts/dev-redis)"` starts `redis-server` in `.data/redis` and exports `REDIS_URL`. `../scripts/dev-redis stop` stops it.
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Typecheck: `uv run mypy`
- Test: `uv run pytest`. Tests need `DATABASE_URL` and `REDIS_URL` and run against real Postgres and Redis.
- Run: `uv run alphapulse api`, `uv run alphapulse worker`, `uv run alphapulse feed`
- One job now, in this process: `uv run alphapulse job run heartbeat`. Holidays: `uv run alphapulse calendar import --year 2027 holidays.csv`. Groww trades: `uv run alphapulse trades import --check export.xlsx` says what an import would do, and without `--check` it imports.
- Migrate: `uv run alembic upgrade head`. Create the next one with `uv run alembic revision --autogenerate --rev-id 0002 -m "add instrument"`, using the next four-digit id.
- Frontend: `bun install`, then `bun run typecheck`, `bun run lint`, `bun run test`, `bun run build` or `bun run dev`. The dev server proxies the api from `127.0.0.1:8000`.
- Full stack: `docker compose up --build` from the repo root. `scripts/smoke-documents http://127.0.0.1:8080` then uploads a synthetic PDF through the web container.
- Git hooks (gitleaks and ruff): `uv run pre-commit install`, once.

## Rules

- Money is `decimal.Decimal` in Python and `Numeric` in Postgres, never float. Send money to the frontend as strings. Type model columns `Mapped[Money]`, `Mapped[Price]`, `Mapped[Quantity]` `Mapped[Crore]` (INR crore exactly as a source states it, up to 24 decimal places) or `Mapped[Usd]` (US dollars paid to a provider such as OpenAI) from `alphapulse.db`, never a bare `Decimal`.
- An enum column is a `StrEnum` from `models/enums.py`. `Base` stores it as text with a CHECK, so a new value needs a migration.
- Autogenerate misses a CHECK added to or changed on an existing table, so write that migration step by hand. `tests/test_db.py` fails if models and migrations build different columns, constraints or indexes.
- Store timestamps as UTC `timestamptz`. Market dates, sessions and schedules are IST: use `alphapulse.clock.IST`. Ruff's DTZ rules reject naive datetimes.
- Code that reads the time takes an `alphapulse.clock.Clock`. Tests pass a fixed one. Never patch time or sleep long.
- No order code. The app sends suggestions and Kushagra places every order himself. `tests/test_no_order_code.py` fails on any broker order method, SDK class or REST path. Do not weaken it. Groww is reached only through `alphapulse/groww/client.py`, whose transport sends its login and holdings read and nothing else; never add the Groww SDK or another Groww URL.
- A route that returns Kushagra's book (his holdings, their quantities and values, his trades, gains and tax, or what to do about a holding) goes in a `PORTFOLIO_ROUTERS` router. An open route that could name a holding takes `BookVisible` from `alphapulse.auth_api` and leaves it out while the portfolio is locked. In the frontend, wrap a part of an open screen that reads a portfolio route in `PortfolioOnly`.
- Add a job: write `def my_job(context: JobContext) -> int` that returns rows changed and is safe to rerun, then add a `Job(...)` to `JOBS`. Its schedule is a crontab line in IST.
- Never type holiday dates from memory. Load them from a source with `import_holiday_list` or `alphapulse calendar import`.
- No scraping. Use only broker APIs under their terms, AMFI's public files, official RSS feeds, files Kushagra uploads, and the monthly portfolio files each AMC publishes on its own website (Kushagra, 21 Nov 2026; fetched once a month into a store, see `spikes/mf-consensus/README.md`).
- Secrets never go in the repo, `.env` or logs. On the VPS only `worker` mounts broker secrets and API keys (FRED, OpenAI, the Groww TOTP token and secret, the Telegram bot token), `feed` mounts only the read-only Upstox token, and `api` holds none.
- OpenAI is the only AI provider. Only `alphapulse/extraction/` calls it, only for documents Kushagra marked as safe to send, and only under the monthly cap.
- Log with the standard `logging` module. `alphapulse.logs` redacts known secret shapes. For a new shape, add a row to `REDACTION_RULES` and a case to `tests/test_logs.py`.
- Read configuration only through `Settings`. Add a field there for a new setting.
- Tests assert behavior a caller can see, not internals.
- Write a comment only for a non-obvious why.

## Commits and PRs

- One branch and one PR per build-order item. Small, ordered commits that each pass the checks.
- Conventional Commits: `type(scope): subject`, imperative, no trailing period. Scopes are `backend`, `frontend`, `compose`, `ci` and `docs`.
- PR body sections, in order: Why, What changed, Scope, Blast Radius, Verification. No em dashes.
- CI must be green: ruff, mypy, pytest, the frontend checks, gitleaks and the Compose boot.
