# How to develop AlphaPulse

The commands, the recipes and the workflow. Read [the rules](RULES.md) before you change code, and [the architecture guide](ARCHITECTURE.md) to find where a change goes.

Run backend commands in `backend/` and frontend commands in `frontend/`.

## Set up a checkout

You need [uv](https://docs.astral.sh/uv/) and [bun](https://bun.sh/). The local database and Redis need no Docker.

1. Install the backend with `uv sync` in `backend/`.
2. Start the local Postgres with `eval "$(../scripts/dev-db)"`. The script starts Postgres in `.data/postgres` and exports `DATABASE_URL`. For the tests, start their own Postgres with `eval "$(../scripts/test-db)"` instead: see the facts below.
3. Start the local Redis with `eval "$(../scripts/dev-redis)"`. The script starts `redis-server` on a socket in `.data/redis` and exports `REDIS_URL`. For the tests, start their own Redis with `eval "$(../scripts/test-redis)"` instead, so test flushes never touch a dev or deployed Redis.
4. Apply the migrations with `uv run alembic upgrade head`.
5. Install the frontend with `bun install` in `frontend/`.
6. Install the git hooks once with `uv run pre-commit install`. The hooks run gitleaks and ruff.

To stop the local stores, run `../scripts/dev-db stop`, `../scripts/test-db stop`, `../scripts/dev-redis stop` and `../scripts/test-redis stop`. Both `scripts/test-db stop` and `scripts/test-redis stop` also shut down any per-worker Redis daemons in `.data/test-workers/`. Before merging or removing a worktree, always stop its test stores (`scripts/test-db stop && scripts/test-redis stop`) so no Postgres or Redis daemons are orphaned. Never run `scripts/dev-db stop` or `scripts/dev-redis stop` in the main checkout on the VPS.

## Run the app

- Run a process with `uv run alphapulse api`, `uv run alphapulse worker` or `uv run alphapulse feed`.
- Run the frontend with `bun run dev`. The dev server proxies the api from `127.0.0.1:8000`.
- Set the login password with `uv run alphapulse auth set-password`. Until a password is set, every protected route answers 503.
- To run the full stack in Docker, run `docker compose up --build` from the repo root. Then `scripts/smoke-documents http://127.0.0.1:8080` uploads a synthetic PDF through the web container.

A script that logs in to a local API over plain HTTP needs `AUTH_COOKIE_SECURE=false` in that API's environment. Otherwise the browser or the script drops the cookie.

## Run the checks

Run every check before a commit.

| Where | Command | What it checks |
|---|---|---|
| `backend/` | `uv run ruff check . && uv run ruff format --check .` | Lint and format. |
| `backend/` | `uv run mypy` | Types, in strict mode. |
| `backend/` | `uv run pytest` (or `uv run pytest -n 2`) | The tests (serial, or on two workers). They need `DATABASE_URL` from `scripts/test-db` and `REDIS_URL` from `scripts/test-redis`. |
| `frontend/` | `bun run typecheck` | Types. |
| `frontend/` | `bun run lint` | oxlint, with warnings as errors. |
| `frontend/` | `bun run test` | The vitest suite. |
| `frontend/` | `bun run build` | The production build. |

Know these facts about the suites before you run them:

- Run the tests on their own Postgres and Redis: `eval "$(../scripts/test-db)"` starts Postgres in `.data/postgres-test` with fsync, full-page writes and synchronous commit off (about a third faster than the dev database; a crash can corrupt it, which is why nothing else uses it), and `eval "$(../scripts/test-redis)"` starts Redis in `.data/redis-test`. `../scripts/test-db wipe` and `../scripts/test-redis wipe` stop and delete them (and `.data/test-workers/`). Both scripts reject symlinks or aliases to the main checkout's live `.data/postgres` and `.data/redis`, and pytest validates the resolved effective `DATABASE_URL` and `REDIS_URL` targets (including URL-decoding, `..`/symlinks, `PGDATABASE`/`PGHOST`/`PGSERVICE`, and worktrees outside `.claude/worktrees/`) and refuses anything that points at `alphapulse_app` or the main checkout's live stores.
- `uv run pytest -n 2` runs the suite on both CPUs. Before the two workers start, the run migrates `alphapulse_template` and copies it to `alphapulse_gw0` and `alphapulse_gw1`; each worker also starts and flushes its own `redis-server` on a socket in `.data/test-workers` and keeps its raw files there. Two workers never share a database, a Redis server or a raw-file directory. A Redis database number would not do: pub/sub channels are shared by every database of a server. On a bigger machine `-n 4` works with no change.
- `scripts/ci-local` defaults to serial pytest on hosts with fewer than 4 CPUs (on the 2-CPU VPS, two workers plus Postgres contend on the 20-second PDF bound without beating serial wall time) and to 2 workers on 4+ CPUs. Override it with `CI_WORKERS=2` (or `CI_WORKERS=4`).
- Without `-n`, as for one test or `--pdb`, the run uses `DATABASE_URL` and `REDIS_URL` as they are. It empties tables in that database and flushes that Redis database.
- Two serial runs on one database break each other, and two parallel runs in the same worktree (or `scripts/ci-local` while a manual run is active in that worktree) also collide because they drop and recreate `alphapulse_template`/`alphapulse_gw*` and flush `.data/test-workers/*.sock`. A parallel run and a serial run in the same worktree do not clash, since the workers use their own databases and Redis sockets.
- On 27 Nov 2026 a full run with `-n 2` took 48 minutes at a load of 5 to 7, and a serial run 48 minutes as the load fell from 4 to 1. The serial run used about 2,100 seconds of CPU (pytest and Postgres), so on this 2-CPU VPS two workers cannot go much under 18 minutes. Run it in the background. While you write a change, run `scripts/ci-local --fast`, which runs lint, types and only the tests the change can affect.
- What keeps a test cheap, so do not undo it: one engine for the whole run; `clean_ops` deletes the rows of only the tables that hold any and skips its first pass after another `clean_ops` test; `engine` migrates only when the schema is not at head; passwords hash at n = 2^10 unless a test is marked `full_scrypt`; the command-line tool imports only the module of the process it runs.
- The frontend suite runs on `Math.max(2, os.availableParallelism())` vitest workers (2 on the 2-CPU VPS). A test file that needs no DOM starts with `// @vitest-environment node`. The per-test limit is 30 seconds and a `findBy` waits up to 10, so a loaded host slows the suite but does not fail it.
- A wait in a test uses `host_limit(seconds)` from `conftest.py`, which adds five start-ups of the command as the host runs now, so a loaded host slows a test but does not fail it. A test that asserts something happens within a time, such as a refusal within one second, keeps its figure.
- A worker that a test starts must set `JOB_CATCH_UP=false`, or it runs real catch-up jobs against the network.

## Use the command line

`uv run alphapulse --help` lists every command. The common ones:

| Command | What it does |
|---|---|
| `uv run alphapulse job run heartbeat` | Runs one job now, in this process. |
| `uv run alphapulse auth status` | Says whether a password and a portfolio lock are set. |
| `uv run alphapulse calendar import --year 2027 holidays.csv` | Loads a year's holiday list from a CSV. |
| `uv run alphapulse trades import --check export.xlsx` | Says what an import of Groww's trade export would do. Without `--check`, the command imports. |
| `uv run alphapulse cas import --check statement.pdf` | Asks for the CAS password at a hidden prompt and says what an import of the statement would do. Without `--check`, the command imports. `--password-stdin` reads the password from a pipe. The PDF has to be on the VPS's disk for this, so delete it from the server once it is imported, or use the upload card on Portfolio, which never writes it. |
| `uv run alphapulse upstox check` | Proves the Upstox login with one read. |
| `uv run alphapulse telegram test` | Sends one test message to Kushagra's chat. |
| `uv run alphapulse tax seed-rules` | Writes the tax rules in `alphapulse.tax.rules` to the database. |
| `uv run alphapulse today build` | Builds today's calls now, as the `daily_calls` job does: only once Groww has synced today and the previous session's closes are stored, and never over a day already stored. |
| `uv run alphapulse picks rebuild-plan --cash 54000` | Builds a new monthly plan from today's holdings and the rupees waiting in Groww, whatever the state of the current one, unless a step was ticked after Groww's latest sync. Without `--cash` the plan counts the stocks only and ticks do not stop it. |

## Add a job

1. Write `def my_job(context: JobContext) -> int`. Return the rows changed. Make the job safe to rerun.
2. Add a `Job(...)` to `JOBS` in `backend/src/alphapulse/jobs/registry.py`. Its schedule is a crontab line in IST.
3. Set `blocks_picks` if the fund picks are wrong or stale while the job fails.

The runner commits the work on `context.session` together with the run's success, and rolls it back if the job raises. A job that must commit part way opens its own sessions on `context.engine`.

## Add a route

1. Add the route to the area's `<area>_api.py` module, or write a new module with its own router.
2. Put a new router in `OPEN_ROUTERS` or `PORTFOLIO_ROUTERS` in `backend/src/alphapulse/api.py`. A route that returns Kushagra's book goes in a portfolio router.
3. Name a new portfolio route in `backend/tests/test_auth_api.py`.
4. If an open route takes `BookVisible`, add the route to `REDACTING_ROUTES` in the same test file, with a test of what the route leaves out.
5. Give each response model a name that no other router uses. Schema names are global in the OpenAPI file, and two models with one class name collide.
6. Run `bun run gen:api` in `frontend/` and commit the generated files.

## Add a screen

1. Write the screen component in `frontend/src/screens/`.
2. Add the screen to `ENTRIES` in `frontend/src/screens/registry.ts`. Use `kind: 'screen'` for a sidebar screen and `kind: 'advanced'` for a screen outside the sidebar. For a tab, add an item to the `tabs` of a `kind: 'tabs'` entry. Every tab after the first sets `segment`.
3. Set `locked: true` when the screen shows the portfolio.
4. Set `param` on an advanced screen whose address takes a value, as the Dossier's `isin` does.

## Change the database

1. Change the model in `backend/src/alphapulse/models/`.
2. Create the next migration with `uv run alembic revision --autogenerate --rev-id 0053 -m "add instrument"`. Use the next four-digit id after the newest file in `backend/migrations/versions/`.
3. Write by hand any step for a CHECK on an existing table. Autogenerate misses it.
4. Set `HEAD` in `backend/tests/test_db.py` to the new id.
5. Run `uv run alembic upgrade head`, then `uv run pytest tests/test_db.py`.

A new value of a `StrEnum` needs a migration that swaps the CHECK. If the value is longer than the old longest value, the migration must also widen the column.

## Add a setting

Add a typed field to `Settings` in `backend/src/alphapulse/settings.py`. The field reads the env var of the same name. For a secret, add a field that names a file, and mount the file only into the process that needs it.

When the setting must be set on the VPS, add it to the matching template in `deploy/systemd/` and say so in the PR.

## Find a known trap

`PROGRESS.md` has a section named "Gotchas learned the hard way". It holds the quirks of each source and the traps of each tool, measured on real data. Search that section for the module or the source before you change it.

## Work on the VPS

All build work runs on the VPS, not on the Mac. Connect with `ssh kushagra-vps`. Tailscale must be up on the Mac.

- The main checkout is `~/code/alphapulse`. The deployed app runs from it, so do not build there.
- Work in a worktree branched from `origin/main`. T3 Code puts its worktrees under `~/.t3/worktrees/`, and other tools use `.claude/worktrees/` in the checkout.
- Put scratch files in `.data/`, which is gitignored. Write no files to `/tmp`, start no tmux session, and install nothing outside the project without asking.
- `uv` is at `~/.local/bin/uv`, so put that directory on `PATH` first. `bun`, `gh` and `git` are installed for every user.
- `gh` is logged in as CoderGhost37, with the `workflow` scope.
- The VPS has 2 CPUs and 8 GB. Keep to about three agents at once.

## Commit and open a PR

- Use one branch and one PR per build-order item. Make small, ordered commits that each pass the checks.
- Write Conventional Commits: `type(scope): subject`, imperative, with no trailing period. The scopes are `backend`, `frontend`, `compose`, `ci` and `docs`.
- Give the PR body these sections in this order: Why, What changed, Scope, Blast Radius, Verification. Use no em dashes.
- CI must be green: ruff, mypy, pytest, the frontend checks, gitleaks and the Compose boot. `.github/workflows/ci.yml` defines the jobs.
- Kushagra gave standing permission to merge a PR without asking, once the checks are green. Merge with a merge commit, then delete the branch and the worktree.
- Stop the worktree's dev database and copy any evidence you need out of the worktree before you merge with `--delete-branch`. The merge removes the worktree.

### While GitHub Actions cannot run

Since late November 2026 every Actions job fails in a few seconds on a billing error. Until Kushagra fixes the billing, run the same steps on the VPS before a merge:

1. Run `scripts/ci-local ~/code/alphapulse/.data/tools/gitleaks` in the worktree, on the exact tree that you will merge. The script runs the backend, frontend and gitleaks jobs, then boots the processes and runs the Compose job's API checks against them. It runs the backend suite with `-n 2` on the worktree's test database (`scripts/test-db`), so it never empties the dev database, and leaves the stores running.
   - A job that already passed on the same files is skipped. The backend job's files are everything outside `frontend/`, and the frontend job's are `frontend/` and `docs/brand/`. So a fix to the frontend alone does not run the backend suite again, apart from the five test files that read across the repo. `--force` runs every job.
   - A pass is remembered only for a clean, committed tree, under `.data/ci-passed/` of the main checkout.
   - `scripts/ci-local --fast` is for the time a change is being written and is not a merge check. `scripts/affected-tests` picks its backend tests from the imports and the file names, and says `ALL` when it cannot tell.
2. Post the results on the PR.
3. Say what stayed unchecked. The VPS runs no Docker, so the image build, the container boot and the render of `compose.vps.yaml` are not run.

Use GitHub CI again once it runs.
