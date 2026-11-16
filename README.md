# AlphaPulse

A private, single-user dashboard for Indian stocks, mutual funds, and gold and silver ETFs.
It reads market data from Upstox, holdings from Groww and fund data from AMFI, and sends suggestions.
It never places orders.

The design is in [the build plan](docs/plan-fable.md).
Conventions for contributors and coding agents are in [CLAUDE.md](CLAUDE.md).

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
| `worker` | Scheduler and jobs. The only process that reads secrets. |
| `feed` | Live market data feed for the watchlist. A stub until build-order item 26. |

## Deploy to the VPS

1. Put the secret files in `/etc/alphapulse`, or set `ALPHAPULSE_SECRETS_DIR` in `.env`: `db_password` and `broker.sops.yaml`.
2. Run `docker compose -f compose.yaml -f compose.vps.yaml up -d --build`.
3. Expose the API to the tailnet with `tailscale serve`. No port listens on a public interface.
