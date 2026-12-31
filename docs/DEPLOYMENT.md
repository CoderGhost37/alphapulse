# How to deploy and operate AlphaPulse

The app runs on Kushagra's VPS as systemd user services, without Docker. This guide says what runs there, how to update the app after a merge, and where each secret is.

Connect with `ssh kushagra-vps`. The main checkout is `~/code/alphapulse`, and the services run from it.

## What runs on the VPS

The unit files and env templates are in `deploy/systemd/`. The live copies of the units are in `~/.config/systemd/user/`. The live env files are in `~/.config/alphapulse/`, with mode 600. An env file holds paths and settings and never a secret.

| Unit | What it runs | Env files |
|---|---|---|
| `alphapulse-postgres` | Postgres from the pgserver package, on the data in `.data/postgres`. | None. |
| `alphapulse-redis` | `redis-server` on the socket `.data/redis/redis.sock`, with nothing saved. | None. |
| `alphapulse-api` | `uv run --frozen alphapulse api` on `127.0.0.1:8000`. | `app.env` |
| `alphapulse-worker` | `uv run --frozen alphapulse worker`. | `app.env`, `worker.env` |
| `alphapulse-feed` | `uv run --frozen alphapulse feed`. | `app.env`, `feed.env` |
| `alphapulse-web` | `vite preview` on `127.0.0.1:8080`. It serves the built frontend and proxies `/api` to the api. | None. |

The app's database is `alphapulse_app`. Tests and builders never touch it.

The Postgres unit serves the same socket that `scripts/dev-db` prints for the main checkout. Never run `scripts/dev-db stop` in the main checkout, because that stops the deployed database.

## Reach the app

Nothing listens on a public interface. `tailscale serve` on the host gives the tailnet HTTPS on the machine's `ts.net` name and forwards to port 8080.

- To turn it on once, run `sudo tailscale serve --bg 8080`. After `sudo tailscale set --operator=$USER`, the command needs no sudo.
- Keep `AUTH_COOKIE_SECURE=true` and open the `https://` address. The login cookie needs HTTPS.
- Set `AUTH_COOKIE_SECURE=false` only if the app is reached over plain HTTP. Otherwise the browser drops the cookie, and the login screen says so.
- `vite preview` refuses a host name that it does not know. On the VPS, a drop-in for `alphapulse-web` in `~/.config/systemd/user/alphapulse-web.service.d/` sets `__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS` to the machine's `ts.net` name.

## Deploy after a merge to main

Run these steps in the main checkout.

1. Pull with `git pull`.
2. Load the app's environment. In `backend/`, run `set -a; . ~/.config/alphapulse/app.env; set +a`.
3. In `backend/`, run `uv run alembic upgrade head && uv run alphapulse tax seed-rules`.
4. If `backend/src/alphapulse/tax/schemes.py` changed, run `uv run alphapulse tax classify-schemes`, or wait for the next `amfi_nav` run.
5. In `frontend/`, run `bun install` if the lockfile changed, then `bun run build`.
6. If a file in `deploy/systemd/` changed, follow the next section first.
7. Restart with `systemctl --user restart alphapulse-api alphapulse-worker alphapulse-feed alphapulse-web`.
8. Check the result. `curl -fsS http://127.0.0.1:8000/healthz` returns `{"status":"ok","database":"ok"}`, and `systemctl --user list-units 'alphapulse-*'` shows six running units.

Read the PR that you deploy for extra steps. `PROGRESS.md` records each one under the feature it belongs to.

## Change a unit or an env file

- For a changed unit file, copy it from `deploy/systemd/` to `~/.config/systemd/user/`, then run `systemctl --user daemon-reload` before the restart.
- For a new setting, add the line from the matching template to the live env file. `deploy/systemd/app.env.example` is for all three processes, `deploy/systemd/worker.env.example` is for the worker, and `deploy/systemd/feed.env.example` is for the feed.
- For a new unit, copy it, write its env file from the template with mode 600, then run `systemctl --user daemon-reload && systemctl --user enable --now <unit>`.

## Read the logs and the state

- `journalctl --user -u alphapulse-worker` shows the worker's log. Use the same command with another unit's name.
- The System tab in the app shows every job with its latest runs, and the Connections card shows each login.
- `uv run alphapulse auth status` says whether a password and a portfolio lock are set, and how many sessions and unlocks are live.
- `uv run alphapulse job run <name>` runs one job now. Load `app.env` and `worker.env` first, as the worker does.

## When Trend 20 waits for a missing bar

The `trendcalm` job runs each trend rule, Trend 20 and Midcap Trend 20, from one read of the bars. It publishes a review only from whole sessions, and checks each review's month boundary against the market calendar. When a bar it needs is missing, the review waits and nothing wrong is shown. When one rule fails, the other is still stored, and the run shows as failed on System with the failed rule's name.

- **See the wait.** Each rule's page says, under its heading, which review is waiting and for which session's closes. The same is in the `waiting` field of the `record` of that rule's newest `trendcalm_run` row.
- **A late close heals itself.** `daily_bars` reads each target from its last stored bar every hour, so closes that Upstox posts late arrive on their own, and the next `trendcalm` run publishes the review.
- **A skipped bar does not.** When Upstox skipped a bar, such as a month-end Nifty 50 bar, and a later bar is already stored, `daily_bars` never reads that day again. To repair it, delete the `index_bar` rows of `NIFTY 50` dated after the missing day, then run `uv run alphapulse job run daily_bars` with `app.env` and `worker.env` loaded. The job reads forward from the last stored day again, which refills the missing day and the deleted ones if Upstox now has them. Then run `uv run alphapulse job run trendcalm`, or wait for its hourly slot. If Upstox still has no bar for that day, the review keeps waiting.

## Secrets

Each secret is one line in a file under `~/code/alphapulse/.data/secrets/`, with mode 600. An env file names the path. Only the process in the table reads the file.

| Secret | File | Read by | Setting |
|---|---|---|---|
| Upstox Analytics Token | `upstox_analytics_token` | worker, feed | `UPSTOX_ANALYTICS_TOKEN_FILE` |
| Groww TOTP token and secret | `groww_totp_token`, `groww_totp_secret` | worker | `GROWW_TOTP_TOKEN_FILE`, `GROWW_TOTP_SECRET_FILE` |
| Telegram bot token | `telegram_bot_token` | worker | `TELEGRAM_BOT_TOKEN_FILE` |
| Grok Bot signing secret | `grok_webhook_secret` | worker | `GROK_WEBHOOK_SECRET_FILE` |
| OpenAI API key | `openai_api_key` | worker | `OPENAI_API_KEY_FILE` |
| FRED API key | `fred_api_key` | worker | `FRED_API_KEY_FILE` |

`TELEGRAM_CHAT_ID` in `worker.env` is the id of Kushagra's own chat with the bot, `@AlphaPulse37Bot`. It is not a secret. Telegram is off only when both the token setting and the chat id are unset. With one set and not the other, each message fails and the inbox shows why.

`GROK_WEBHOOK_URL` in `worker.env` is the HTTPS address of Kushagra's Grok Bot routine's webhook, and `APP_URL` is where he opens the app, for each alert's link. The URL stays out of the repo and every log, since it may carry the routine's own key. The Grok Bot channel is off, silently, while either the URL or the secret setting is unset. With both set and one unusable, such as a URL that is not HTTPS or a missing secret file, the first alert waiting says why in the inbox.

For a local run that needs a secret, set the same setting to the file's path in that process's environment.

The api holds no secret. The login password and the portfolio password exist only as scrypt hashes in Postgres.

Ask Kushagra for a secret with the `request_secret` tool, never in chat.

### Replace the Upstox token

The Analytics Token is read-only and cannot place orders. The `upstox_token_check` job reads its expiry daily, and the Connections card shows it. A reminder arrives 14, 3 and 1 days before the expiry and on the day. The token in use on 25 Nov 2026 expires on 3 Sep 2027 at 03:30 IST.

1. Generate a new Analytics Token on the Upstox developer page, on the Analytics tab. The new token cancels the old one.
2. Write the token over the token file. Keep mode 600 and one line.
3. Press Run check now on the Connections card, or run `uv run alphapulse job run upstox_token_check`.

The feed reads the token file each time it connects, and a halted feed tries again every 5 minutes. To use the new token at once, run `systemctl --user restart alphapulse-feed`.

### Replace the Groww TOTP token and secret

These two can mint a token that places orders, so only the worker reads them. The worker makes each six-digit code in memory and never stores the access token.

1. On the Groww Cloud API keys page, open the dropdown beside Generate API key and choose Generate TOTP token.
2. Write the token and the secret over the two files. Keep mode 600 and one line each.
3. Press Run sync now on the Connections card, or run `uv run alphapulse job run groww_holdings`.

An older Groww approval key is still in `groww_api_key` and `groww_api_secret`. No env file names it. `GROWW_API_KEY_FILE` and `GROWW_API_SECRET_FILE` are read only when neither TOTP setting is set. That key logs in only on a day that Kushagra approved it on Groww Cloud. He can revoke it on the keys page and delete the two files.

### Replace the Telegram bot token

The token can send as the bot and read what is sent to the bot, and nothing else.

1. Send `/revoke` or `/token` to @BotFather.
2. Write the new token over the file. Keep mode 600 and one line.
3. In `backend/`, with `worker.env` loaded, run `uv run alphapulse telegram test`.

### Set up or replace the Grok Bot webhook

The secret signs each alert, so the routine can tell AlphaPulse's posts from anyone else's. It cannot read or change anything in the app.

1. Make a secret of at least 32 characters, such as `openssl rand -hex 32`, and give the same value to the routine.
2. Write it over `grok_webhook_secret`. Keep mode 600 and one line.
3. Put the routine's HTTPS webhook in `GROK_WEBHOOK_URL` in `worker.env`, then run `systemctl --user restart alphapulse-worker`.

The next urgent alert goes out on the `suggestions` or `live_alerts` job's next run, and the digest on the `suggestions` job's. Settings, Alert channels, turns Grok Bot or Telegram off per alert type.

#### What the routine receives

Each delivery is one `POST` with `Content-Type: application/json` and three headers:

| Header | Value |
|---|---|
| `X-AlphaPulse-Timestamp` | Unix seconds when it was signed. |
| `X-AlphaPulse-Delivery` | The delivery's id: `alert-<suggestion id>` for an urgent alert, `digest-<IST date>-<hash>` for a digest, where the hash is of the alerts in it. |
| `X-Signature` | `sha256=` and the hex HMAC-SHA256, under the shared secret, of the timestamp, a `.`, and the exact body bytes. |

To check a post, compute the HMAC of `<X-AlphaPulse-Timestamp>.<raw body>` with the secret, compare it with `X-Signature` in constant time, and refuse a timestamp more than 5 minutes old. Then drop each alert whose `suggestion_id` was already taken. A post that arrived but whose answer was lost is sent again, because AlphaPulse cannot tell it from one that never arrived. An urgent alert keeps its delivery id, but a digest sent again may hold fewer alerts under a new id, so the delivery id alone is not enough.

The body:

```json
{
  "schema": "alphapulse.alerts/1",
  "delivery_id": "alert-412",
  "delivery": "urgent",
  "sent_at": "2026-12-31T09:05:12+05:30",
  "alerts": [
    {
      "suggestion_id": 412,
      "alert_type": "stop_met",
      "symbol": "TATASTEEL",
      "name": "Tata Steel Ltd",
      "isin": "INE081A01020",
      "headline": "TATASTEEL met its stop at the close, so Today sells it",
      "action": "Its close and its 50-day average are both under its 200-day average, Today's exit. Today lists the sale for this session; check it and place it yourself.",
      "numbers": {"trade_date": "2026-12-31", "prices_session": "2026-12-30", "close": "138.20", "ema50": "141.07", "ema200": "144.90", "rank": "34", "held": "120", "shares": "120"},
      "created_at": "2026-12-31T09:05:00+05:30",
      "link": "https://<APP_URL>/"
    }
  ]
}
```

- `delivery` is `urgent` for a stop met or a big move, sent alone as soon as it is built, and `digest` for the rest, sent together in one post from 16:00 IST. Take a digest with a 2xx and skip an item the routine cannot read, since refusing the post sends every alert in it again.
- `alert_type` is `stop_met`, `drop_out_risk`, `big_move` or `buy_blocked`. Every value in `numbers` is a string, money included, so none passes through a float, and a figure that is not known is left out: a `big_move` at a circuit limit may have no `previous_close` or `change_pct`. Each type's fields are the `StopMet`, `DropOutRisk`, `BigMove` and `BuyBlocked` models in `backend/src/alphapulse/alerts/detail.py`; `buy_blocked` carries `money_needed`, what one more slot of it costs at its limit with Groww's charges, with none of his cash taken off.
- `link` is the screen it is about: Today for a stop met, a holding near the exit and a strong buy waiting, and Alerts for a big move. Without `APP_URL` it is the path alone.
- Any 2xx answer counts as delivered. A 429, a 5xx or no answer is tried again after 1 and then 4 seconds; then the alert waits for the job's next run, for up to a day from when it was due. An alert whose type he turned off for Grok Bot during a pause is left out of the next try, so that digest has a new delivery id. Any other status is not tried again until the next run, and a 400, 413 or 422, which refuses one body, does not hold back the alerts behind it. Answer 422, not a 5xx, to an alert the routine cannot handle: a 5xx reads as the routine being down and stops that run's later posts, the digest among them. The inbox shows each failure as `Grok Bot answered HTTP <status>`. No log line holds the URL, the secret or the body: only the delivery id and the suggestion ids.

### Set the login password and the portfolio lock

Run these in `backend/` on the VPS, with `app.env` loaded. Each asks for the password twice at a hidden prompt.

- `uv run alphapulse auth set-password` sets the login password. Until it is set, every protected route answers 503 with that command. Setting it again ends every session and lifts a lock-out.
- `uv run alphapulse auth set-portfolio-lock` sets the portfolio password. It needs 6 characters and must differ from the login password. Setting it again ends every unlock.
- `uv run alphapulse auth clear-portfolio-lock` removes the lock.

## The Compose stack

`compose.yaml` is the dev stack for the Mac. It runs Postgres, Redis, the migrations, `api`, `worker`, `feed` and the web app behind nginx on `127.0.0.1:8080`.

`compose.vps.yaml` is an overlay for a VPS that runs Docker. The live VPS does not use it. The overlay removes the published database ports, turns on a database password, mounts each secret from `ALPHAPULSE_SECRETS_DIR`, which defaults to `/etc/alphapulse`, and takes `TELEGRAM_CHAT_ID`, `GROK_WEBHOOK_URL` and `APP_URL` from the host's environment. Every secret file must exist for the stack to start, so leave `grok_webhook_secret` empty while there is no webhook. To use it, run `docker compose -f compose.yaml -f compose.vps.yaml up -d --build`. Under Compose, set the login password with `docker compose exec api alphapulse auth set-password`.

`backend/tests/test_processes.py` checks that `compose.vps.yaml` mounts each secret only into the process that may read it. Nothing checks the systemd env templates.
