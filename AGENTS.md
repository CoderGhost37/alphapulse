# AlphaPulse

A private, single-user dashboard for Indian stocks, mutual funds, and gold and silver ETFs.
It tells Kushagra what to buy and sell from what India's fund managers hold. He places every order himself.

## Read first

Read `PROGRESS.md` first in a new thread. It says what is built and what is next. Update it in the PR that changes what it says.

Then read the guide that covers your task:

- `docs/OVERVIEW.md` says what the app does, for whom, and what its words mean.
- `docs/ARCHITECTURE.md` says where the code lives and how the parts connect.
- `docs/RULES.md` lists every rule and the check that enforces it. Read it before you change code.
- `docs/DEVELOPMENT.md` has the commands, the recipes for a new job, route, screen or migration, and the commit and PR format.
- `docs/DEPLOYMENT.md` says how the app runs on the VPS, where each secret is, and how to update the app after a merge.
- `docs/DATA-SOURCES.md` lists each source the app may read, and the sources it must not.
- `docs/TODAY-V2.md` is the rule behind Today's daily calls and every backtest that chose it. Read it before you change `backend/src/alphapulse/daily/rule.py`.
- `docs/plan-fable.md` is the design record behind the numbered build-order items. Read it before you start one. It predates fund picks, so it does not describe the app as it is now.

## Rules with no exception

- No order code. The app sends suggestions and never places, changes or cancels an order.
- No scraping. Read only the sources in `docs/DATA-SOURCES.md`.
- No secret in the repo, in `.env` or in a log.
- Money is `decimal.Decimal` in Python, `Numeric` in Postgres and a string in the frontend. It is never a float.
- A route that returns Kushagra's book goes in `PORTFOLIO_ROUTERS`.

## Checks before a commit

- In `backend/`, run `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest`.
- In `frontend/`, run `bun run typecheck && bun run lint && bun run test && bun run build`.

When you change what a guide says, change the guide in the same PR.
