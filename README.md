# AlphaPulse

A private, single-user dashboard for Indian stocks, mutual funds, and gold and silver ETFs.
It reads market data from Upstox, holdings from Groww and fund data from AMFI, and sends suggestions.
It never places orders.

[The overview](docs/OVERVIEW.md) says what the app does now. [The build plan](docs/plan-fable.md) is the design record.
[AGENTS.md](AGENTS.md) says which guide in `docs/` covers what: the overview, the architecture, the rules, development, deployment and the data sources.

## Run it locally without Docker

You need [uv](https://docs.astral.sh/uv/) and [bun](https://bun.sh/).

1. Install the backend: `cd backend && uv sync`
2. Start a local Postgres and export `DATABASE_URL`: `eval "$(../scripts/dev-db)"`
3. Apply migrations: `uv run alembic upgrade head`
4. Start the API: `uv run alphapulse api`
5. In another shell, check it: `curl localhost:8000/healthz` returns `{"status":"ok","database":"ok"}`.
6. Start the frontend: `cd frontend && bun install && bun run dev`

## Run it with Docker Compose

`docker compose up --build` starts Postgres, Redis, the migrations, `api` on `127.0.0.1:8000`, `worker`, `feed` and the web app on `127.0.0.1:8080`.

## Processes

| Process | Does |
|---|---|
| `api` | HTTP API and UI. Holds no broker secrets. |
| `worker` | Scheduler and jobs. Reads broker secrets and API keys. |
| `feed` | Live quotes for held and watched names. Reads only the Upstox token. |

## Deploy to the VPS

The app runs on the VPS as systemd user services. [The deployment guide](docs/DEPLOYMENT.md) has the units, the steps after a merge and the secrets. No port listens on a public interface.
