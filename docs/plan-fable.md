# India personal investment dashboard: build plan

## Context

Kushagra wants a single-user dashboard for his Indian stocks and mutual funds. Scout's spec (13 Nov 2026) is the source. This plan expands it into a buildable design. The working folder is empty, so everything is new.

Constraints carried from the spec, applied throughout:

- **No scraping** of NSE, Screener, Tickertape, Trendlyne, Moneycontrol or ET. Only broker APIs under their terms, AMFI's public files, and files the user downloads himself.
- **Signals, not tips (SEBI).** Every rule is user-configured and editable. No buy/sell badges, no ranked picks, no sharing, no public URL.
- **Groww TOTP expiry is unverified.** The Python docs say "no expiry", the cURL docs say "daily approval". A live token test settles it before the auth worker is built.
- **Live data is paid**: ₹499/month + 18% GST (about ₹589), or ₹4,999/year + GST (about ₹5,899). It is not in the free trial.

### One gap the spec does not call out

The free Groww trial excludes live quotes, LTP, OHLC **and historical candles**. The holdings endpoint returns quantity and average price, not a current price. So on the free tier the dashboard **cannot value the stock holdings at all**. Mutual funds are unaffected (AMFI is free). This makes the equity price source the first real decision (question 1).

## Architecture

Two data planes, as the spec recommends. The end-of-day plane is the system of record. The live plane is an optional add-on.

| Process | Runs | Does |
|---|---|---|
| `api` | always | FastAPI. Serves the UI and JSON. Holds no broker secrets. |
| `worker` | always | Scheduler and all ingestion jobs, token broker, end-of-day rule evaluation, notifications. The only process that can read the TOTP secret. |
| `postgres` | always | All durable data. |
| `feed` | live add-on only | One GrowwFeed connection during market hours. Writes ticks to Redis. |
| `redis` | live add-on only | Last-tick cache and pub/sub. Not needed in the base product. |

The base product is three containers. The live add-on is a Docker Compose profile that adds two more.

**Market data port.** One interface with three capabilities: `daily_bars`, `ltp_snapshot`, `stream`. Groww is the first adapter. A second broker fits behind the same interface later without touching the rest.

## Stack

- **Backend:** Python 3.12, `uv`, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, httpx, official `growwapi` + `pyotp` (pinned with hashes).
- **Jobs:** APScheduler inside `worker`, a `job_run` ledger table, and Postgres advisory locks. No Celery.
- **Maths:** own small indicator module (EMA, SMA, Wilder RSI, MACD, ATR) with golden-value tests. `Decimal` for money. XIRR via a bracketed root finder.
- **MF statement parsing:** `casparser` (open-source CAMS/KFintech CAS parser). Confirm it handles a real statement in the spike.
- **Frontend:** Vite + React + TypeScript single-page app, TanStack Query, TypeScript client generated from the OpenAPI schema, `lightweight-charts` for candles.
- **Hosting:** Docker Compose. Develop on the Mac. See question 2 for where it runs.

## Data model

Spec entities, plus the ones needed for lots, jobs and auditing (marked +).

| Group | Tables | Notes |
|---|---|---|
| Reference | `instrument`, `scheme`, `account`+ | ISIN is the stable key for instruments. `account` is a demat account or an MF folio. `scheme` carries AMFI code, plan (direct/regular), option, SEBI category and a `tax_class` the user can confirm. |
| Prices | `price_bar`, `nav_snapshot` | Daily bars always. Intraday bars only with the live add-on, kept 90 days. Live quotes live in Redis, never Postgres. |
| Ledger | `transaction`+, `lot`, `lot_match`+, `cash_flow`, `corporate_action`, `holding_snapshot`+ | `lot_match` links a sell to the lots it consumed. `holding_snapshot` is the broker's view, used only to reconcile. |
| Tax | `tax_rule`+, `exit_load_schedule`+ | Rates and holding periods are dated rows with a source URL and verified-on date, not code. |
| Alerts | `alert_rule`, `alert_event`, `alert_delivery`+, `watchlist`+ | `alert_event` stores the exact inputs that fired it. |
| Research (later phases) | `fundamental_snapshot`, `shareholding_snapshot`, `fund_metric_snapshot`, `macro_snapshot`, `news_item` | Built only once a permitted source is chosen. |
| Ops | `broker_session`+, `job_run`+, `raw_artifact`+, `user_settings` | `broker_session` holds the encrypted access token and its expiry. `raw_artifact` keeps each downloaded file with a hash for replay. |

## Ingestion jobs

All times IST. Every job is idempotent, records a `job_run` row, and raises a data-health alert on failure.

| Job | When | Source | Tier |
|---|---|---|---|
| Token mint | Driven by the token's `expiry` field; first guess 06:05 | Groww `/v1/token/api/access` (TOTP) | Free |
| Token health check | 08:45 on trading days | Cheap non-trading call | Free |
| Instruments sync | 08:00 daily | Groww instruments CSV | Free |
| Holdings sync | 08:50, 16:30 | Groww `/v1/holdings/user` | Free |
| Daily bars | 16:30, retry 19:00 | Market data port | Needs a price source (question 1) |
| AMFI NAV | 21:30, 23:30, then 07:30 and 10:30 next day | `NAVAll.txt` | Free |
| AMFI TER | Monthly | AMFI TER spreadsheets | Free |
| Reconciliation | After holdings sync and after any import | Internal | n/a |
| End-of-day rule evaluation | After daily bars and after NAV | Internal | n/a |
| Alert outcome fill | Nightly | Internal | n/a |

### Groww TOTP auth flow

1. `worker` reads the TOTP token and secret from the secrets store, generates the 6-digit code in memory, and calls the token endpoint.
2. It stores the access token (encrypted) and the returned `expiry` in `broker_session`. Other processes read the token from there. Nothing else ever mints.
3. The next mint is scheduled from `expiry`, not from a hard-coded 06:00.
4. Guards: one mint at a time (advisory lock); a self-imposed cap of 20 mints per day against Groww's 150; never reuse a TOTP code (wait for the next 30-second window); retry at 1, 5 and 15 minutes, then stop and notify.
5. Clock check: compare the host clock with the `Date` header on Groww's response and warn on skew.
6. A long block (the Reddit report of a throttle until 05:30) trips a circuit breaker. The dashboard keeps working from stored end-of-day data.

**Live token test (Phase 0, before any auth code).** A throwaway script that answers:

- What does the `expiry` field say on a real TOTP-minted token?
- Does a token minted the previous evening still work at 05:55, 06:05 and 06:30?
- Does an unattended mint work on days 2 and 3 with no click on the Groww Cloud keys page?
- Does minting a second token invalidate the first? (Matters once `feed` runs alongside `worker`.)
- Does the key page offer a read-only scope?
- What does the holdings payload contain, and how far back does the trades/order list go?

If daily approval turns out to be required even for TOTP, the design falls back to a morning notification with a one-tap link, and the dashboard runs on stored data until approved.

### AMFI NAV feed

- Fetch `NAVAll.txt` once per slot. Keep the raw file.
- Expected format (verify on first fetch): semicolon-separated rows of scheme code, two ISIN columns, scheme name, NAV, date; with category and AMC header lines between blocks. Parser tolerates blank lines and `N.A.` values.
- Upsert on `(scheme_code, nav_date)`. Store all schemes, not only held ones, so the fund explorer can compute rolling returns later.
- Checks: row count within 10% of the previous file, large one-day NAV moves flagged (not rejected), stale-date detection that knows about holidays.
- History: AMFI's history download in 90-day windows, throttled, as a one-time backfill. `mfapi.in` only as a cross-check, never as the source of truth.
- The four polling slots also record when each scheme's NAV actually appears, which answers the spec's open question on publish time.

### Holdings and lots

- **Mutual funds:** Groww's API has no MF endpoints. Import a CAMS+KFintech detailed CAS PDF through an upload screen. Parse in memory, do not keep the PDF or its password. Manual entry as a fallback.
- **Stocks:** the holdings API gives only quantity and average price. Lots need dates, so do a one-time import of Groww's trade history export, then keep it current from holdings snapshots and the trades endpoint.
- **Reconciliation:** if the sum of open lots does not equal the broker's quantity for an ISIN, that holding shows "unreconciled" and its tax preview is disabled until fixed.

## Tax-lot handling

- **Lot fields:** account, instrument or scheme, acquisition date, original and remaining quantity, unit cost, fees, STT-paid flag, source, parent lot (for splits and bonuses), `locked_until` (ELSS), optional 31 Jan 2018 fair value.
- **Matching:** FIFO within one demat account for shares and within one folio for fund units. My understanding is that FIFO is the tax rule for demat holdings, not a preference, so other methods are offered only as a what-if. Worth confirming with a CA.
- **Holding period:** calendar months ("more than 12 months"), not a 365-day count.
- **Rates as data:** `tax_rule` rows seeded from the spec's table (equity 20% short-term, 12.5% long-term above ₹1.25 lakh; debt funds bought from 1 Apr 2023 at slab; pre-2023 debt and "other" funds per the spec). Section labels come from the row, since the 2025 Act renumbered them. A reminder fires every 1 April to re-verify.
- **Scheme tax class:** seeded from the SEBI category, never guessed from the name. Hybrids, gold and fund-of-funds start as "needs review" and the preview shows a warning until the user confirms.
- **Sell preview:** lots consumed, gain per lot, short or long term, days to long-term, exit load, remaining ₹1.25 lakh exemption for the year, estimated tax with cess and the user's surcharge and slab settings, and "waiting N days changes tax by ₹X". Calculator only. It never delays or places anything.
- **Corporate actions:** v1 is manual entry (type, ratio, date) prompted by a reconciliation mismatch. Splits keep the original date; bonus lots get zero cost and the allotment date.
- **Exit loads:** entered per scheme by the user with a link to the scheme document. I know of no free official machine-readable source.

## Alert rules

A rule is data: scope, horizon tag (short or long), condition, parameters, cadence, cooldown, delivery channels. The engine is a pure function from rule and data to an optional signal.

| Family | Examples | Cadence | Default |
|---|---|---|---|
| Price | Close crosses a level; drawdown from peak or cost; distance from 52-week high/low | End of day | Off until added |
| Trend presets | EMA crosses 9×21, 25×50, 50×100, 100×200, optional 50×200; RSI(14) re-crossing 30/70 after a stay; MACD crosses; volume spike | Daily bar close | Off; labelled "example from Varsity" with a whipsaw warning |
| Portfolio | Position weight over a cap; allocation drift from target | End of day | Off until thresholds set |
| Tax | Lot within N days of long-term, with the rupee difference; ELSS lock ending | End of day | On |
| Mutual fund | NAV drawdown; TER change; scheme renamed or merged; SIP date reminder | After NAV ingest | Off until added |
| Thesis | Scheduled re-check reminder; later, debt spike, pledge jump, negative operating cash flow | Scheduled; later on fundamentals ingest | Reminder on |
| Data health | Token mint failed; NAV stale; lots unreconciled; rate-limit breaker tripped | On job result | On |
| Live (add-on) | Tick price cross; stop hit; trailing stop; intraday bar-close indicators | Tick or 1/5-minute bar | Off |

Rules that keep this on the right side of SEBI and keep it quiet:

- Wording is always "your rule fired: RSI(14) closed at 28.4, your threshold is 30". Never "buy" or "sell".
- Every threshold is editable and shows where its seed value came from.
- A short-term setup cannot be activated without a stop. Position size is `(capital × risk %) / (entry − stop)`, and there is no default risk %.
- Each rule has a state (armed, fired, cooling down) and a dedupe key of rule + instrument + session, so a rule fires once per condition, not once per tick.
- A journal records each fired alert and the price 1, 5 and 20 sessions later, for his own review.

## Screens

| Screen | In v1 | Notes |
|---|---|---|
| Today | Yes | Value, day change, open alerts, data-health strip, disclaimer banner. Macro strip later. |
| Holdings | Yes | Stocks and funds together; lots, XIRR, weights, reconciliation badge. |
| Import | Yes | CAS upload, trade history upload, manual lot and corporate-action entry. |
| Tax lot desk | Yes | Sell preview and realised gains for the year. |
| Rules and alerts | Yes | Rule editor, presets, fired-alert journal. |
| Dossier (stock or scheme) | Yes, thin | Chart with chosen indicators, lots, alerts, thesis notes. Fundamentals table later. |
| Settings | Yes | Tax profile, indicator defaults, notification channel, token and job status, "revoke and stop" button. |
| Watchlist (live) | Add-on | Live tiles with a "stale since" marker. |
| Fund explorer | Later | Category, TER, rolling returns, exit load, SIP calculator, overlap. |
| Screener | Later | Needs a fundamentals source. |

## Security for the API keys

The TOTP secret is a standing credential that can mint tokens able to place orders. The design limits both the chance of a leak and what a leak can do through this app.

- **No order code exists.** The Groww wrapper exposes an allowlist of read methods only. A CI test fails if any order method is referenced. Because nothing places orders, the static-IP regime does not apply.
- **Storage:** macOS Keychain when run on the Mac; a `sops` + `age` encrypted file mounted only into `worker` on a server. Never in the repo, never in `.env`. `gitleaks` runs pre-commit and in CI.
- **Isolation:** `api` and the frontend never see the secret. The access token is encrypted at rest in Postgres with a key from the same store.
- **Logs:** a redaction filter strips tokens, codes and `Authorization` headers. The auth request body is never logged.
- **Network:** no public ingress. Reached over Tailscale, plus a single-user login. Database backups are encrypted and exclude secrets.
- **Rotation:** a written runbook (revoke on the Groww Cloud keys page, re-enrol), and a settings button that wipes the stored token and pauses broker jobs.
- **Scope:** if the token test finds a read-only key scope, use it.

## Paid live WebSocket watchlist (add-on)

- **Gating:** a config flag plus an entitlement probe. On start, `worker` makes one LTP call. If Groww refuses it, the UI shows "live data not subscribed" with the price, and everything else works unchanged.
- **Feed process:** runs only on trading days, about 09:00 to 15:35. Subscribes LTP for the watchlist, depth only where asked. Default cap 50 symbols; hard cap below the documented 1,000, not the blog's 3,000.
- **Flow:** ticks go to a Redis hash and a pub/sub channel. `api` relays them to the browser over server-sent events, throttled to one update per symbol per second. The UI never calls Groww directly.
- **Recovery:** reconnect with backoff; after a reconnect, one REST LTP snapshot (50 symbols per call) heals the gap. If ticks stop, tiles show "stale since hh:mm:ss", then fall back to the previous close.
- **Rules:** tick rules and intraday bar-close rules are evaluated from the same stream. Bars are built in the feed process and written on close.
- **Budget:** a token bucket per Groww rate-limit type, set to half the documented limit.
- **Turning it off:** cancel the subscription, clear the flag. No other part of the product depends on it.

If Groww paid data is also chosen as the end-of-day price source (question 1), the subscription is already in place and this add-on is only the socket work.

## Build order (PR-sized)

**Phase 0: spikes.** Throwaway scripts; each ends in a short findings note.
1. Groww TOTP live token test (list above).
2. AMFI file format, publish times over three nights, history endpoint.
3. Parse one real CAS and one real Groww trade export.
4. Only if subscribed: candle history depth, feed limits, LTP parameter naming.

**Phase 1: fund ledger, no broker.**
5. Repo scaffold, Compose, CI, `gitleaks`, redacting logger.
6. Core schema: reference, ledger, prices, ops tables.
7. Job runner, `job_run` ledger, IST market calendar.
8. AMFI NAV ingest with fixtures and checks.
9. AMFI history backfill.
10. CAS import to transactions to FIFO lots, reconciled against statement balances.
11. Frontend shell, login, Holdings and Today for funds, disclaimer banner.
12. Cash flows and XIRR.

**Phase 2: stocks on Groww.**
13. Secrets store and token broker, built to the Phase 0 findings; status panel in Settings.
14. Read-only Groww wrapper, rate buckets, error mapping, instruments sync.
15. Holdings sync, trade history import, equity lots, reconciliation.
16. Market data port, daily-bar adapter and backfill, equity valuation (depends on question 1).
17. Unified Holdings with allocation and weights.

**Phase 3: tax desk.**
18. `tax_rule` tables and seed, scheme tax class, holding-period maths with property tests.
19. Sell preview API and Tax lot desk screen.
20. Manual corporate actions, lot adjustment, realised-gains report.

**Phase 4: rules and alerts (end of day).**
21. Indicator module with golden tests.
22. Rule schema, engine, events, dedupe and cooldown.
23. Notifications and the rule editor with labelled presets.
24. Journal, tax and data-health alerts, position-size calculator.
25. Dossier screen.

**Phase 5: live add-on (optional, paid).**
26. Entitlement probe, flag, Redis, watchlist model and screen.
27. Feed process with calendar, reconnect and snapshot healing.
28. Server-sent events stream and live tiles.
29. Tick rules, intraday bars, breaker back to end-of-day.

**Phase 6: research depth (each needs a source decision).**
30. Fund explorer with TER ingest and rolling returns.
31. Fundamentals adapter, dossier table, thesis-broken alerts.
32. Screener with editable thresholds.
33. Macro strip and official RSS news.

Server deployment (Compose on a VPS, Tailscale, encrypted backups, runbook) is one PR that slots in whenever question 2 says it is needed; at the latest before Phase 4.

## Verification

- **Phase 0:** findings notes exist and the token-expiry question has a dated, observed answer.
- **Phase 1:** import a real CAS; units per folio match the statement; NAVs match AMFI's site for five spot-checked schemes; XIRR matches a spreadsheet for one fund.
- **Phase 2:** lot totals equal Groww's holdings for every ISIN; the token refreshes unattended for five consecutive mornings; a search of the codebase finds no order method.
- **Phase 3:** sell previews match hand calculations for five cases: equity short-term, equity long-term across the ₹1.25 lakh line, a lot one day short of 12 months, a debt fund bought after 1 Apr 2023, and an ELSS lot still locked.
- **Phase 4:** replaying stored bars fires each preset exactly once per crossing; indicator values match a reference series.
- **Phase 5:** pull the network mid-session and confirm the stale marker, reconnect and snapshot heal; confirm the product is fully usable with the flag off.
- **Throughout:** unit tests on parsers with saved fixtures, CI green, `gitleaks` clean.

## Questions for Kushagra

1. **Where do stock prices come from?** The free Groww trial has none. *Default:* build funds and lots on the free tier, then take Groww monthly (about ₹589) for one month to probe history depth before paying yearly. *Reason:* one broker, one set of terms, and a month is enough to test Groww's contradictory history claims. If you have an Upstox account (you have an Upstox skill installed), its free data API is the alternative.
2. **Where does it run?** *Default:* Docker Compose on your Mac at first, moved to a small Mumbai VPS over Tailscale before alerts go live. *Reason:* a sleeping laptop misses the morning token refresh and any market-hours alert.
3. **Do you want the short-term live watchlist in v1?** *Default:* no; build it last, behind a flag. *Reason:* nothing in the long-term book needs ticks, and it is the only part that costs money.
4. **Store the TOTP secret for unattended login, or paste a token each morning?** *Default:* store it, encrypted, readable by `worker` only. *Reason:* unattended refresh is the point of TOTP; pasting daily removes the standing credential but makes the dashboard stale whenever you forget.
5. **Will this ever place orders?** *Default:* never from this codebase. *Reason:* it keeps the static-IP and algo rules out, and caps what a leaked secret can do through the app.
6. **Cash equity and funds only, or F&O and commodities too?** *Default:* cash equity and funds only. *Reason:* MCX is contradicted in Groww's docs, and F&O brings option chains and different tax treatment.
7. **Can you get a CAMS+KFintech detailed CAS covering all your funds?** *Default:* CAS upload is the only fund import, plus manual entry. *Reason:* Groww's API has no fund endpoints, and one CAS covers every platform under your PAN.
8. **Can you export your full Groww trade history, and is there anything outside it?** (Other demat accounts, shares transferred in, lots bought before February 2018.) *Default:* one import of the Groww export, one demat account, no pre-2018 grandfathering. *Reason:* the holdings API has no purchase dates, and each exception adds lot logic.
9. **Your tax profile:** slab rate, surcharge bracket, resident status, gains realised elsewhere this year? *Default:* resident individual, 30% slab, no surcharge, 4% cess, all editable. *Reason:* debt-fund tax and the remaining ₹1.25 lakh exemption depend on it.
10. **Fundamentals: defer, enter by hand, or pay a vendor?** Roughly how many stocks do you hold? *Default:* defer; v1 dossier has thesis notes and a link out to Screener for reading. *Reason:* no free licensed source is confirmed, and it is the largest open cost.
11. **How should alerts reach you?** *Default:* a Telegram bot plus the in-app list. *Reason:* free, instant, and no email deliverability work.
12. **Macro strip and news in v1?** *Default:* no; later, from official report files you download and official RSS. *Reason:* automated pulls of index P/E, VIX and flows are not confirmed as permitted.
13. **Is the stack acceptable?** Python and FastAPI, Postgres, React. *Default:* as above. *Reason:* Groww's official SDK is Python; say so if you would rather maintain TypeScript end to end.
