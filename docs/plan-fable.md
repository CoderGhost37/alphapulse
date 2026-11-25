# AlphaPulse: build plan

_Last updated 16 Nov 2026, after Kushagra's answers to the first round of questions._

> **Status on 25 Nov 2026.** This plan is the design record behind the numbered build-order items. It does not describe the app as it is now.
>
> - Since 24 Nov 2026 the app recommends through fund picks, which this plan does not cover. `docs/OVERVIEW.md` says what the app does now.
> - `PROGRESS.md` says which build-order items are built, and refers to each as "main plan item N".
> - Where this plan and the code differ, the code and the guides in `docs/` are right.

## Context

Kushagra wants a single-user dashboard for his Indian stocks, mutual funds, and gold and silver ETFs. It should cover both a long-term book and a short-term book. Scout's spec (13 Nov 2026, `docs/spec-scout.tsx`) is the source. This plan turns it into a buildable design. The repo holds only docs so far, so everything is new.

### Decisions so far

| Topic | Decision |
|---|---|
| Market data | **Upstox**, free. Prices, history, the live WebSocket and fundamentals, all through Upstox's 1-year read-only Analytics Token. |
| Holdings | **Groww Trade API, free tier.** Holdings and trades only. No Groww market data subscription. |
| Mutual funds | AMFI files for NAV and TER; CAMS+KFintech CAS upload for units. |
| Hosting | Mac for local development. Kushagra's **VPS** for the running system. |
| Books | **Both long-term and short-term in v1.** The live watchlist is in v1, not an add-on. |
| Orders | **The app never places orders.** It sends Kushagra a **suggestion** every time something needs his attention. He places any order himself. |
| Asset scope | Stocks, mutual funds, and gold and silver **ETFs**. **No F&O, no MCX contracts, no SGBs, no app-only digital gold.** |
| Tax profile | **Resident individual**, **new regime**, slab **25%**, no surcharge. **No gains realised yet in FY 2026-27**; no carried-forward losses assumed. |
| Transparency | **Every detail is visible in the UI.** Nothing that matters is hidden in the backend (see "Nothing hidden"). |
| Notifications | **Grok Bot** (routine webhook) is primary; **Telegram** is secondary for urgent copies, fallbacks, data health and approvals. |
| Rule proposals | **The app also proposes rules.** Proposals are never switched on automatically; Kushagra accepts, edits or dismisses each one. See "Rule proposals". |
| Portfolio size | About **20** stocks and ETFs today, up to **50**. Sizing: 100 live symbols (holdings plus watchlist). |
| Stack | Python + FastAPI, Postgres, React: approved. |
| Groww login | **Groww TOTP is stored** (encrypted, `worker` only) for unattended holdings sync. Phase 0 still confirms whether the token needs daily approval. |
| Imports | **CAS** for all mutual funds. **Groww only** for stocks and ETFs: one demat, one trade export, nothing held elsewhere. |
| Macro and news | **In v1.** See "Macro strip and news". |
| Upstox API versions | Use **v3** wherever it exists (candles, quotes, WebSocket); **v2** only for what has no v3 (fundamentals, news, market information, FII/DII, instruments). See "Upstox API versions". |
| Research funnel | **Top-down stock selection** (global macro → India → sector Z-scores → sector metrics → Nifty 500 screen → equity research) is a module of AlphaPulse. Design in `docs/plan-research-funnel.md`. |

### Constraints carried from the spec

- **No scraping** of NSE, Screener, Tickertape, Trendlyne, Moneycontrol or ET. Only broker APIs under their terms, AMFI's public files, and files Kushagra downloads himself.
- **Suggestions are for Kushagra only.** This is a private tool for his own money, so SEBI's adviser rules do not apply as long as it is never shared, sold or used for anyone else. Every suggestion shows the rule and numbers behind it, and every threshold is his to edit. No public URL, no sharing.
- **Groww TOTP expiry is unverified.** The Python docs say "no expiry", the cURL docs say "daily approval". A live test settles it before the Groww login code is built.

## Login frequency

| Source | How often Kushagra logs in | How |
|---|---|---|
| Upstox | Once a year | Generates an Analytics Token on the Upstox developer page and pastes it into Settings (until the secrets store is built, replaces the token file on the server). The app reminds him 14 days before it expires. |
| Groww | Never, up to once on each day he trades | Depends on the Phase 0 TOTP test. If TOTP needs daily approval, the app only asks on days the holdings could have changed, and uses the last snapshot otherwise. |
| Mutual funds | About quarterly | SIP units are estimated from NAV between uploads. A quarterly CAS upload corrects any differences. |

## Architecture

The end-of-day plane is the system of record. The live plane runs in v1 for the short-term book, but nothing in the long-term book depends on it.

| Process | Runs | Does |
|---|---|---|
| `api` | always | FastAPI. Serves the UI, JSON and a server-sent events stream. Holds no broker secrets. |
| `worker` | always | Scheduler, all ingestion jobs, token checks, rule evaluation, suggestions, notifications. The only process that can read broker secrets and API keys. |
| `feed` | trading days, 09:00 to 16:05 IST | One Upstox WebSocket connection for the market strip's indices and the held and watched names. Writes the latest quotes to Redis, and later builds intraday bars (item 28). Reads only the read-only Upstox token, which the socket needs. |
| `postgres` | always | All durable data. |
| `redis` | always | Last-tick cache and pub/sub. |

**Two ports, so a provider can be swapped later without touching the rest:**

- **Market data port:** `daily_bars`, `intraday_bars`, `quote_snapshot`, `stream`, `fundamentals`. Upstox is the only adapter.
- **Portfolio port:** `holdings`, `trades`. Groww is the only adapter.

Instruments are joined across the two providers by ISIN.

## Stack

- **Backend:** Python 3.12, `uv`, FastAPI, SQLAlchemy 2 + Alembic, Pydantic v2, httpx. Upstox through plain `httpx2` behind one guarded transport (see Upstox API versions), and the official `growwapi`, plus `pyotp` for the Groww TOTP (pinned with hashes).
- **Jobs:** APScheduler inside `worker`, a `job_run` ledger table and Postgres advisory locks. No Celery.
- **Maths:** own small indicator module (EMA, SMA, Wilder RSI, MACD, ATR) with golden-value tests. `Decimal` for money. XIRR via a bracketed root finder.
- **Fund statements:** `casparser` for CAMS/KFintech CAS. Confirm on a real statement in the spike.
- **Frontend:** Vite + React + TypeScript, TanStack Query, a TypeScript client generated from the OpenAPI schema, `lightweight-charts` for candles. Brand tokens from `docs/brand/`.
- **Hosting:** Docker Compose. Mac for development; the VPS for the running system, reached over Tailscale with no public ports.

## Nothing hidden: transparency in the UI

Kushagra wants to see the details, not just results. The rule for every screen is: **any number can be opened to show where it came from.**

- **"How was this calculated" drawer** on every computed figure (value, XIRR, tax estimate, indicator value, position size). It shows the formula, every input with its source and as-of time, and the intermediate steps.
- **Source and freshness on every price and NAV:** "Upstox, 15:29:58" or "AMFI, NAV dated 14 Nov". Old data is visibly marked stale.
- **Suggestion detail:** the rule that fired, its parameters, the exact inputs at that moment, a chart marking the trigger, the tax and exit-load preview, and the outcome 1, 5 and 20 sessions later.
- **System screen:**
  - Every scheduled job with its last run, next run, duration, rows changed and any error.
  - Broker connections: token status and expiry date for Upstox; login state and last sync for Groww.
  - Rate-limit use per provider bucket, live.
  - The WebSocket: connected or not, subscribed symbols, ticks per minute, last tick time.
  - Reconciliation status per holding: lots versus broker quantity.
- **Raw data viewer:** each downloaded file and API response (secrets redacted), with its hash. A figure can be traced back to the response it came from.
- **Notification log:** every message sent, on which channel, and whether it was delivered.
- **Audit log:** imports, manual edits, rule changes and settings changes, with before and after values.

## Data model

Spec entities, plus the ones needed for lots, jobs, suggestions and auditing (marked +).

| Group | Tables | Notes |
|---|---|---|
| Reference | `instrument`, `scheme`, `account`+ | ISIN is the key for stocks and ETFs. An `asset_class` field (equity, gold, silver, fund) drives allocation and tax. `account` is a demat account or an MF folio. `scheme` carries AMFI code, plan, option, SEBI category and a `tax_class` Kushagra confirms. |
| Prices | `price_bar`, `nav_snapshot` | Daily bars for every held or watched instrument. Intraday bars for the watchlist, kept 90 days. Live ticks stay in Redis. |
| Ledger | `transaction`+, `lot`, `lot_match`+, `cash_flow`, `corporate_action`, `holding_snapshot`+ | `lot_match` links a sell to the lots it used up. `holding_snapshot` is Groww's view, used to reconcile. |
| Tax | `tax_rule`+, `exit_load_schedule`+, `tax_profile`+ | Rates and holding periods are dated rows with a source URL and verified-on date, not code. |
| Rules and suggestions | `alert_rule`, `alert_event`, `suggestion`+, `notification`+, `watchlist`+ | `alert_event` stores the exact inputs that fired. `suggestion` is the message built from one or more events. |
| Research | `fundamental_snapshot`, `shareholding_snapshot`, `fund_metric_snapshot`, `macro_snapshot`, `news_item` | All in v1. `fund_metric_snapshot` holds each live scheme's rolling returns by horizon (item 29). |
| Ops | `provider_session`+, `provider_status`+, `job_run`+, `raw_artifact`+, `audit_log`+, `user_settings` | `provider_session` holds encrypted tokens and expiry dates. `provider_status` holds each provider's latest login check and no token. `raw_artifact` keeps each download and response with a hash. |

## Ingestion jobs

All times IST. Every job is idempotent, records a `job_run` row (shown on the System screen) and raises a data-health alert on failure.

| Job | When | Source |
|---|---|---|
| Upstox token check | Daily 07:00 | Cheap market-data call; also counts days to expiry |
| Groww login | Per the Phase 0 finding; first guess 06:05 | Groww `/v1/token/api/access` |
| Instruments sync | 08:00 daily | Upstox instruments file; Groww instruments CSV for the ISIN join |
| Holdings sync | 08:50, 16:30 | Groww `/v1/holdings/user` (stocks and ETFs) |
| Daily bars | 16:00, retry 17:00 | Upstox historical candles |
| History backfill | Once per new instrument | Upstox daily bars from 2000; intraday from 2022 for watchlist names |
| Fundamentals | Weekly, plus after a results date | Upstox fundamentals API (8 endpoints) |
| News | Every 30 min in market hours, hourly otherwise | Upstox `/v2/news` for holdings and watchlist; SEBI, RBI and PIB RSS |
| Macro | VIX and indices live; FII/DII daily 19:00; Nifty valuation daily or monthly; RBI and CPI on release | See "Macro strip and news" |
| Upstox announcements watch | Weekly | Upstox developer announcements page; new deprecations raise an alert |
| AMFI NAV | 21:30, 23:30, then 07:30 and 10:30 next day | `NAVAll.txt` |
| AMFI TER | Monthly (3rd, 08:00 IST), plus each month of the last year not yet stored complete | AMFI's scheme-wise TER workbook and its scheme master |
| SIP unit estimate | Day after each SIP date, once NAV is in | Internal; replaced by the CAS on upload |
| Reconciliation | After holdings sync and after any import | Internal |
| Rule evaluation | After daily bars, after NAV, and live from the feed | Internal |
| Suggestion outcome fill | Nightly | Internal |

- **Built (21 Nov 2026), daily bars beyond the Nifty 500.** The `daily_bars` job fetches the Nifty 500 index, its current members, every watched name and every gold or silver ETF Kushagra tracks, each once, and backfills a new one from 2000. Upstox does not mark ETFs or what they hold, so Kushagra tracks each with its class in Settings or with `alphapulse instruments track`, audited. Since the manual ledger (21 Nov 2026) every instrument with an open lot is fetched too. Intraday history for watchlist names is not built.

### Upstox Analytics Token

- One token per account, valid one year, read-only (GET calls only; it cannot place, change or cancel orders).
- Works without a static IP for market quotes, historical data, market information, fundamentals, news and the WebSocket. Upstox's portfolio and account endpoints need a static IP, but we don't use them: holdings come from Groww.
- Kushagra generates it on the Upstox developer page (Analytics tab) and pastes it into Settings. Generating a new one cancels the old one.
- The app checks it daily and sends reminders 14, 3 and 1 days before expiry.
- **Built (21 Nov 2026), without the secrets store or notifications.** The `upstox_token_check` job (07:00 IST daily, in the worker) reads the token file, takes the expiry from the JWT's `exp` claim without checking the signature, and makes one `GET /v2/market/status/NSE` to confirm Upstox accepts it, unless the token has expired. The result goes in `provider_status`, never the token: status (`ok`, `expiring` within 14 days, `expired`, `rejected` on 401 or 403, `missing`, `unreadable`, and `unconfirmed` when Upstox does not answer), expiry, check time, HTTP status and why. Until item 21, each reminder (14, 3 and 1 days before, and the expiry day) is a warning in the worker's log, and any status but `ok` or `expiring` fails the run so the System screen's jobs card names it. `GET /api/connections` and the System screen's Connections card show it with Run check now. The token stays in its file and Kushagra replaces the file; pasting it into Settings waits for the secrets store, because the API must hold no secret.

### Groww login

1. `worker` reads the Groww credential from the secrets store, logs in and stores the access token (encrypted) with its `expiry`.
2. The next login is scheduled from `expiry`, not a hard-coded 06:00.
3. Guards: one login at a time (advisory lock); a self-imposed cap of 20 per day against Groww's 150; never reuse a TOTP code; retry at 1, 5 and 15 minutes, then stop and notify.
4. Clock check against the `Date` header on Groww's response.
5. A long block trips a circuit breaker. The dashboard keeps running on the last holdings snapshot and Upstox prices.

**Live token test (Phase 0, before any Groww login code):**

- What does `expiry` say on a real TOTP-minted token?
- Does a token minted in the evening still work at 05:55, 06:05 and 06:30?
- Does an unattended login work on days 2 and 3 with no click on the Groww Cloud keys page?
- Does the key page offer a read-only scope?
- What does the holdings payload contain? How far back do trades go?

If TOTP needs daily approval, the fallback is a morning Telegram message with an Approve button. The app only asks on days the holdings could have changed.

- **Built (22 Nov 2026), read only, with the approval key instead of TOTP.** The worker logs in at each holdings sync with the API key and a checksum of the secret, reads the holdings and drops the token; nothing stores it, so there is no next login to schedule and no `provider_session` row. One guarded transport sends Groww only `POST /v1/token/api/access` and `GET /v1/holdings/user`, and `tests/test_no_order_code.py` fails on any other Groww URL, any order path and the Groww SDK. A refused login shows as `needs_approval`, `rejected` or `unconfirmed` on the Connections card and fails the run; the dashboard keeps the last good snapshot. The daily cap, retries, clock check and circuit breaker are not built, since two scheduled logins a day stay far under Groww's limit.
- **Built (23 Nov 2026), the TOTP login.** With `GROWW_TOTP_TOKEN_FILE` and `GROWW_TOTP_SECRET_FILE` set, the worker logs in with the TOTP token as bearer and `key_type: totp` with the six-digit RFC 6238 code (HMAC-SHA-1, 30-second steps) it makes in memory from the base32 secret, so no click on Groww Cloud is needed; `pyotp` is not a dependency. The approval key is read only when neither TOTP setting is set. The request is the same `POST /v1/token/api/access`, so the transport's allowlist is unchanged. A refused TOTP login (400, 401 or 403) shows as `rejected`, and the code, the token and the secret are removed from any reason Groww echoes them in. A live login on 23 Nov 2026 answered the Phase 0 questions it could: the token's `expiry` is 06:00 IST the next morning, and no approval was asked. The stored access token, the login scheduled from `expiry` and the alert for a login outside the schedule are still not built.

### AMFI NAV feed

- Fetch `NAVAll.txt` once per slot. Keep the raw file.
- Expected format (verify on first fetch): semicolon-separated rows of scheme code, two ISIN columns, scheme name, NAV and date, with category and AMC header lines between blocks. The parser tolerates blank lines and `N.A.` values.
- Upsert on `(scheme_code, nav_date)`. Store all schemes, for the fund explorer later.
- Checks: row count within 10% of the previous file; large one-day moves flagged, not rejected; stale-date detection that knows about holidays.
- History: AMFI's 90-day-window download as a one-time backfill. `mfapi.in` only as a cross-check.

### Holdings and lots

- **Mutual funds:** CAS upload, parsed in memory; the PDF and its password are not kept. SIP units are estimated from NAV between uploads and marked "estimated" in the UI. Manual entry as a fallback.
- **Stocks:** Groww's holdings give quantity and average price only. Lots need dates, so do a one-time import of the Groww trade history export, then keep it current from holdings snapshots and the trades endpoint.
- **Gold and silver:** ETFs sit in the demat, so they come through Groww holdings and the trade export like stocks, tagged `asset_class` gold or silver.
- **Reconciliation:** if open lots do not add up to the broker's quantity for an instrument, the holding shows "unreconciled" and its tax preview is disabled until fixed.
- **Built (21 Nov 2026), the manual path.** Kushagra enters accounts (a demat as its broker and a label, a folio as its AMC and number, no secret), transactions (buy, sell, switch in or out, dividend reinvestment, `source = manual`, with fees, an STT-paid flag and a note) and splits and bonuses on the Import screen. Each change is audited and rebuilds the holding's FIFO lots in the same database transaction, and a change that would leave any sell beyond what the lots hold is refused with the reason. A split or bonus is entered already confirmed and rebuilds every account that holds the share; for a listed share the form is filled from what Upstox lists (#59). The Holdings screen shows each holding per account and in total at the latest stored close or NAV, with invested cost, unrealised gain, weight, the asset class or the fund's tax class, and XIRR, each figure opening its working, and a sheet of open lots (term today under the tax rules, days to long-term, ELSS lock) and realised matches. Dividends and IDCW payouts are entered by hand on Import with their TDS (21 Nov 2026); XIRR counts them gross and Holdings shows income received. The CAS import and SIP estimates are not built.
- **Built (22 Nov 2026), the Groww holdings sync and reconciliation.** At 08:50 and 16:30 IST on trading days the worker writes Groww's quantity and average price for each ISIN in the Groww demat for the IST date, replacing an earlier sync that day. Each holding with lots is `reconciled` or `unreconciled` against the open lots on that date, and an unreconciled one has no sell preview. A Groww holding with no transaction yet is `no_lots`: Holdings shows its quantity, Groww's average price and its value at the latest close, marked "lots not imported yet", outside every ledger figure, until the trade export is imported. An ISIN that is neither stored nor a share Upstox lists, including a gold or silver ETF not tracked yet, is named and left out.
- **Built (23 Nov 2026), the Groww trade export.** Kushagra downloads his stocks order history from Groww as an XLSX and uploads it on Holdings or Import, or runs `alphapulse trades import`, which with `--check` only says what it would do. An export covers a period and shares can be older than it, so an instrument's trades become transactions (`source = groww`) only when every export uploaded so far accounts for the whole holding: replayed from nothing they never sell more than was bought, and the open lots, after stored splits and bonuses, equal Groww's quantity at its latest sync, 0 for a name Groww no longer lists. Any other instrument is left untouched and named with the reason, usually that an earlier year is missing. Exports are joined on the exchange, the exchange's id and the date, so earlier years can come later and nothing is added twice. The amount is the row's value and the price is that value over the quantity; the export has no charges, so fees are 0. Only rows marked Executed are trades. Lots stay current by uploading a newer export: the Groww client sends only the login and the holdings read, so the trades endpoint named above is not called.

## Tax-lot handling

- **Lot fields:** account, instrument or scheme, acquisition date, original and remaining quantity, unit cost, fees, STT-paid flag, source, parent lot (splits, bonuses and demergers), `available_from` (the first date it could be sold, when later than the acquisition date), `locked_until` (ELSS), optional 31 Jan 2018 fair value.
- **Matching:** FIFO within one demat account for shares and one folio for fund units. Other methods appear only as a what-if. Worth confirming with a CA.
- **Holding period:** calendar months ("more than 12 months"), not a 365-day count.
- **Rates as data:** `tax_rule` rows seeded from the spec's table. Section labels come from the row, since the Income-tax Act 2025 renumbered them. A reminder fires every 1 April to re-check.
- **Tax profile:** stored in `tax_profile` and editable in Settings. Seeded with: resident individual, new regime, slab 25%, no surcharge, 4% cess. No gains realised so far this year and no carried-forward losses; from now on the app computes realised gains itself from Groww trades and the CAS. The same profile is recorded in Kushagra's Notion.
- **Scheme tax class:** seeded from the SEBI category, never guessed from the name. Hybrids and fund-of-funds start as "needs review"; gold and silver ETFs are their own class, and a class the category settles counts without an override (decided 21 Nov 2026).
- **Gold and silver tax:** seeded as `tax_rule` rows and verified before use. Gold and silver ETFs fall in the "other" bucket in the spec's table: long-term after 12 months at 12.5%, short-term at slab.
- **Sell preview:** lots used, gain per lot, short or long term, days to long-term, exit load, remaining ₹1.25 lakh exemption, estimated tax with cess, surcharge and slab, and "waiting N days changes tax by ₹X". Every line opens to show its working.
- **Corporate actions:** Upstox's corporate-actions endpoint flags them; Kushagra confirms before lots are adjusted. Splits keep the original date; bonus lots get zero cost and the allotment date.
- **Built (23 Nov 2026), demergers.** A third corporate action, entered whole by hand on Import because no source states its terms: the company that demerged, the ex-date, the company that left, the shares allotted for every so many held and the percent of the cost of acquisition the company's notice moves to the new shares. Each lot held at the start of the ex-date keeps its quantity and date and loses that percent of its unsold cost and fees; the company that left gets a lot with exactly what moved, the same acquisition date, so the holding period carries over, and available from the ex-date. Its lots are worked out from the other holding's lots each time they are read, so every change there is followed, in chains too. A fraction of a share stays in the lots until the cash paid for it is entered as a sell of the fraction. A lot from before 1 Feb 2018 that went through a demerger is not estimated. See PROGRESS.md.
- **Exit loads:** entered per scheme with a link to the scheme document. **Built (21 Nov 2026):** typed in from the scheme document on the scheme sheet in Funds and listed in Settings, audited, never seeded; the sell preview charges each lot the tier for its own allotment date and takes the load off the gain, since SEBI sets the repurchase price at the NAV less the load and the Act taxes the consideration received. A free-units rule is shown, not computed. See PROGRESS.md.
- **Built (item 16, 20 Nov 2026):** `tax_rule` rows with verbatim official passages (`alphapulse tax seed-rules`), `choose_rule` over them, `tax_profile` edited in Settings, scheme tax classes from the SEBI category with an audited override, and a re-check reminder every 1 April. The Income Tax Department's site refused the VPS, so the rules cite the CBDT FAQs, AMFI's note and the Finance Bill 2026 memorandum; gold and silver ETF rules and a few older-lot cases need review. See PROGRESS.md.
- **Built (item 17, 21 Nov 2026):** the sell preview (`POST /api/tax/preview`) and realised gains for a financial year (`GET /api/tax/realised`), computed when read and never stored, on the Tax lot desk. The sale is replayed through the lot engine as one more disposal, so FIFO and the cost shares are the engine's. Each lot's rule comes from `choose_rule`; a rule under review, a scheme class Kushagra has not confirmed, a share lot without STT on its purchase or an indexed rule shows "cannot estimate" with the reason and its gain. Tax is per rule at the stored percent or the profile's slab, with the 112A exemption shared across the year (the profile's realised gains plus stored sells), then surcharge and cess from the profile. A locked ELSS lot is shown with its date and left out. "Waiting N days changes tax by ₹X" is worked for short-term lots turning long-term within 60 days, at the same price. Exit loads are charged per lot once entered (see Exit loads). Since #92 (22 Nov 2026) the estimated tax is the sale's financial year after set-off, with the sale less without it: the profile's realised gains and carried-forward losses and the year's stored sells set off with the sale's gains and losses under sections 108, 111 and 198 of the Income-tax Act, 2025 (536(2)(n) for losses from before 1 Apr 2026), each rate's gains and losses netted first as in Schedule CG Table E, then each net loss where it saves the most tax, so a loss shows what it saves and what carries forward. See PROGRESS.md.
- **Built (item 18, the realised-gains report, 23 Nov 2026):** for any financial year from FY 2000-01, `GET /api/tax/realised` works the year as a sell preview on the same day works it without its sale: the profile's realised gains and carried-forward losses when the profile is for that year, then every stored sell, through the one set-off engine. The Tax lot desk shows the year's tax after set-off with its steps, the gains by charge, what carries forward and each sold part with its section, picks the year from those with a sell, and downloads the parts as CSV (`GET /api/tax/realised.csv`) with exact decimals and no totals. A year before 1 Apr 2023 shows its gains as cannot estimate, since no stored rule covers those transfers. Losses carried out of a year are shown, not fed into the next. Quarterly advance-tax figures, ITR schedule layouts, the 31 Jan 2018 fair value and the CII are not built. See PROGRESS.md.

## Rules and suggestions

A rule is data: scope, book (short or long), condition, parameters, cadence, cooldown and channels. The engine is a pure function from rule and data to an optional event. Events become **suggestions** sent to Kushagra.

### What a suggestion looks like

> _Illustrative only; the symbol and numbers are made up._
> **Suggestion: review a sell of 12 XYZ (short-term book)**
> Your rule "9×21 EMA cross, 15-min" fired at 14:15: EMA9 ₹742.10 crossed below EMA21 ₹743.05.
> Your stop for this position is ₹735. Last price ₹740.40 (Upstox, 14:15:03).
> If sold now: short-term gain ₹1,180, estimated tax ₹272.
> [Open in AlphaPulse] [Snooze 1 day] [Mute this rule]

- Every suggestion names the rule, its parameters and the exact inputs. The "Open" link goes to the suggestion detail page (see "Nothing hidden").
- The app suggests; Kushagra decides and places any order himself. No order code exists.
- A short-term rule cannot be switched on without a stop. Suggested size is `(capital × risk %) / (entry − stop)`, and there is no default risk %.
- Each rule has a state (armed, fired, cooling down) and a dedupe key of rule + instrument + session, so it fires once per condition, not once per tick.
- Suggestions can be batched: urgent ones (stop hit, live rule fired) go immediately; end-of-day ones go in one evening digest.
- The journal records each suggestion, what Kushagra did, and the price 1, 5 and 20 sessions later.
- **Built (21 Nov 2026), item 20, end of day only.** A rule (`alert_rule`) is a condition with its parameters, a scope (one instrument, the watchlist names on the rule's book, every holding with an open lot, or names in research or candidate state), a book, a cooldown in sessions and an optional stop; a short-term rule cannot be switched on without one, and a stop needs a rule on one instrument. Every create, save, switch and delete is audited and bumps the rule's version. The conditions are the price and trend families on daily bars: close crossing a price, close within a band of the 52-week high or low, close down from its peak, EMA cross, RSI back across a level after a stay, MACD cross and volume spike. The `rules` job (16:30 and 17:30 IST on trading days) replays each rule over the stored bars of every name in scope, with indicators over the whole history, from the later of the day the rule was saved and the day the name came into scope, and stores an `alert_event` with the rule as it was and every input for each session it fires on. Each rule and name has a state (armed, fired, cooling down) in `alert_rule_state`; the dedupe key is rule, instrument and session. The Rules screen lists rules, their state per name and the events, each with its working. Channels, suggestions, presets, NAV rules and live rules are items 21, 22, 22a and 26 to 28.
- **Built (22 Nov 2026), items 21 and 22, the in-app part.** Each `alert_event` becomes one `suggestion`, and so does a job whose latest run failed and the Upstox token at 14, 3 and 1 days before its expiry and on the day (data health). A suggestion says what to consider in words fixed per condition, by which way its signal leans and whether the name is held, and never carries an order. The `suggestions` job builds them every 5 minutes; each has a source key, so building again adds nothing. Every suggestion goes through each channel, with a `notification` row for each; only the in-app inbox exists, and Grok Bot and Telegram wait for their credentials. The Suggestions screen lists them open first and newest first, filtered by state and kind; each opens the rule, its parameters and the exact inputs, and can be snoozed for a day or a week, dismissed, or marked acted with a note, each move audited. Today shows the open count and the newest three. The journal, the chart, the tax preview and Mute this rule are still to come.

### Rule proposals

The app does not only wait for Kushagra to write rules. It also **proposes** them. A proposal is a ready-made rule with its parameters filled in for one holding or watchlist name. It does nothing until Kushagra accepts it.

**Where proposals come from** (fixed, readable generators; no black-box model):

| Trigger | Example proposal |
|---|---|
| New short-term position, or a watchlist name moved to the short-term book | Stop at a multiple of ATR(14) below entry (2× as an editable starting value, not a sourced rule) and a trailing stop, with the rupee risk shown |
| New long-term holding | Quarterly thesis re-check; debt-to-equity and promoter-holding alerts at thresholds set from its own 5-year history and the sector benchmark |
| A lot nearing 12 months | "Tell me 30 days before this lot turns long-term", with the tax difference |
| Position weight drifting | A weight cap at the current weight plus a margin |
| Holding with no rules at all | The relevant trend preset (for example 50×200 EMA), labelled as a Varsity example |
| A rule that fires too often | A wider threshold or a longer cooldown |

**Each proposal shows its evidence:**

- Why it was proposed (the trigger) and every parameter, all editable before accepting.
- A **backtest on stored bars** for that instrument: how many times it would have fired in the last 1, 3 and 5 years, the average move 5 and 20 sessions after each firing, and how often it reversed within 3 sessions (whipsaws).
- A plain warning that past firings say nothing certain about the future, and that small samples are noise.
- The firing chart, so he can see each past trigger.

**Flow:** proposals collect in a Proposals tab on the Rules screen. New ones go to Grok Bot in a weekly digest, or straight away for a new position's stop. Accept turns it into a normal rule; Edit opens the rule editor; Dismiss records the reason so the same proposal is not repeated for 90 days. Every accepted rule remembers which proposal it came from, so the journal can show how proposed rules perform against hand-written ones.

### Rule families

| Family | Examples | Cadence | Default |
|---|---|---|---|
| Price | Close crosses a level; drawdown from peak or cost; distance from 52-week high/low | End of day | Off until added |
| Trend presets | EMA crosses 9×21, 25×50, 50×100, 100×200, optional 50×200; RSI(14) re-crossing 30/70 after a stay; MACD crosses; volume spike | Daily bar close | Off; labelled "example from Varsity" with a whipsaw warning |
| Live (short-term book) | Price cross; stop hit; trailing stop; 5/15-minute bar-close indicators | Tick or bar close | Off until added; stop rules on for every short-term position |
| Portfolio | Position weight over a cap; allocation drift from target | End of day | Off until thresholds set |
| Tax | Lot within N days of long-term, with the rupee difference; ELSS lock ending | End of day | On |
| Fundamentals (long-term book) | Debt-to-equity jump; promoter holding drop; negative operating cash flow; P/E versus own 5-year median | After fundamentals ingest | Off until added; thresholds editable, with sector benchmark shown |
| Mutual fund | NAV drawdown; TER change; scheme renamed or merged; SIP reminder | After NAV ingest | Off until added |
| Thesis | Scheduled re-check reminder per holding | Scheduled | On |
| Data health | Token expiring; login failed; NAV stale; lots unreconciled; WebSocket down; rate-limit breaker tripped | On job result | On |

### Notification channels

**Decided:** Grok Bot is the primary channel. Telegram is the secondary one. Kushagra already has a Grok Bot subscription, so neither costs anything extra.

| Channel | Role | What goes there |
|---|---|---|
| **Grok Bot routine webhook** | Primary | Every suggestion. The routine summarises it, adds context (for example recent news on the stock) and messages Kushagra. |
| **Telegram bot** | Secondary | Short copies of urgent items (stop hit, live rule fired), anything Grok Bot did not accept, data-health alerts, token-expiry reminders and Groww approval prompts. Buttons: Open, Snooze, Mute, Approve. |
| In-app Suggestions inbox | Always | Everything, with full detail. |
| Email via Gmail SMTP | Optional | Weekly summary, off by default. |
| OpenAI dots via MCP Events | Later | Same as Grok Bot, after a spike (see below). |

Other free options considered and not used for now: web push, self-hosted ntfy, Discord webhooks. Not free and excluded: WhatsApp Business API, SMS, Pushover.

**How the Grok Bot channel works:**

- A Grok Bot routine has a webhook trigger with its own URL and key. AlphaPulse POSTs the suggestion as JSON with `Authorization: Bearer <key>`. The routine's instruction says what to do with it; a starting draft lives in the repo, and it ends with "never place orders".
- **Fallback to Telegram:** a `200` only means the routine run started. Any other response, a timeout or a paused routine sends the suggestion to Telegram instead, and the System screen shows the failure.
- **Rate limits:** Grok Bot limits how often a routine can be woken, so end-of-day suggestions go as one batched POST each evening. Urgent ones go one at a time, and a short copy also goes to Telegram so nothing time-critical depends on one service.
- **Each POST starts a new run**, not a message in an existing chat. Every payload carries the suggestion ID and a link back to its detail page in AlphaPulse.
- **Payload level:** "full" by default (the suggestion with prices, quantities and tax), so Grok can be useful. "Minimal" (rule name, symbol, link) is one switch away in Settings. Full means portfolio details reach xAI.
- **Delivery log:** every POST, its response code and any fallback appear in the notification log on the System screen.
- **Built (23 Nov 2026), the Telegram bot, sending only.** With `TELEGRAM_BOT_TOKEN_FILE` and `TELEGRAM_CHAT_ID` set, the `suggestions` job copies each open suggestion of the last 24 hours to Kushagra's chat with his bot through `sendMessage`, as plain text with no figures, and writes a `notification` row for Telegram beside the in-app one; a refused message is retried every 5 minutes. Until the Grok Bot channel exists Telegram takes every suggestion, the Upstox token reminders among them (14, 3 and 1 days before the expiry and on the day). The inbox shows each channel's delivery and why one failed. The buttons, the evening digest and the notification log on System are not built.
- **Built (23 Nov 2026), reminders for manual inputs.** Some sources refuse the server or forbid automated collection, so Kushagra uploads their files. The `suggestions` job reminds him once when each is due, as a data-health suggestion in the inbox and on Telegram: AMC portfolio files missing from the consensus store, the Nifty 50 P/E file, AMFI's market-cap list, the Nifty 500 list, an RBI policy statement and Groww holdings without matching lots. `PROGRESS.md` lists which inputs are automatic and why the others are not.

### AI assistant extras (later)

- **Read-only AlphaPulse MCP server:** tools such as `get_suggestion`, `get_holding` and `get_rule` so an assistant can pull details itself. It needs a public HTTPS endpoint (Tailscale Funnel or a Cloudflare tunnel) with OAuth, the only exception to "no public ports". It has no write tools.
- **OpenAI dots:** there is no official "send a message to a dot" API; the supported path is MCP Events on the server above. Build only after a spike.

## Macro strip and news

In v1. Official or licensed sources only; no scraping. Every figure shows its source and as-of date.

| Item | Source | Refresh |
|---|---|---|
| Nifty 50 | Upstox v3 quotes and WebSocket | Live in market hours |
| FII and DII net flows | Upstox `/v2/market` analytics (FII, DII endpoints, launched 11 May 2026) | Daily after publication |
| Nifty 50 P/E, P/B, dividend yield | NSE Indices historical reports (niftyindices.com). Its terms forbid automated collection, so Kushagra downloads the history by hand and uploads it | Daily or monthly |
| RBI repo rate and policy dates | RBI press releases (official RSS) | On meeting days |
| CPI inflation | MOSPI press release, entered or parsed on release | Monthly |
| News on holdings and watchlist | Upstox News API (`/v2/news`): per instrument or `holdings` category, last 7 days, up to 30 instruments per call | Every 30 minutes in market hours, hourly otherwise |
| Regulatory and policy news | Official RSS from SEBI, RBI and PIB | Hourly |

- **Today:** the latest research run, portfolio value, Nifty 50, last FII/DII print, Nifty P/E against its own history, next RBI date and the top headlines for his holdings.
- **Built (21 Nov 2026): the Today screen.** The home page reads the built routes: the strip compacted to Nifty 50, Sensex, VIX and the last FII and DII print, the next RBI date shown as not built, and since the same day Nifty P/E against its own history from uploaded files (see below); the book's value, day change (each held position's latest close or NAV against the one before), unrealised gain and XIRR; what needs Kushagra (failed jobs, the Upstox token, stale or missing prices, unentered splits and bonuses, unconfirmed scheme classes, tax rules needing review), each linking to where it is fixed; the watchlist's largest 1-day moves; the funnel's latest run, top sectors, shortlist and board; and the newest Upstox headlines for names held, watched or in research. Held shares and ETFs now join the news job's followed names. Open suggestions are shown since the same day (see Rules and suggestions).
- **Market screen:** full series and charts for each macro item.
- **News feed:** grouped by holding, each item with headline, summary, source link and time. AlphaPulse stores headlines, summaries and links only, not article text.
- **Grok Bot:** suggestions can include the last few headlines on that stock, so the routine has context.
- **Built (21 Nov 2026): the News feed.** Upstox news for watchlist and candidate names (holdings join when they exist) every 30 minutes from 09:00 to 15:30 IST on weekdays and hourly otherwise, and the official RSS of SEBI, RBI (press releases and notifications) and PIB (press releases) hourly, kept 90 days, on Research → News and the Dossier's News tab. The feed lists items newest first with a filter by source and by name rather than grouped by holding, since there are no holdings yet. Upstox sends only each name's latest 3 items, and PIB's feed sends no times.
- **Built (21 Nov 2026): the end-of-day market strip.** Nifty 50, Sensex, Nifty Bank, Nifty Midcap 150, Nifty Smallcap 250 and India VIX from Upstox's daily bars (backfilled from 2000 where Upstox has them), with 1-day, 1-month and 1-year changes and VIX against its 1-year range, and FII and DII net flows in the cash market from Upstox's `/v2/market/fii` and `/dii` at 19:00 IST with an 08:00 catch-up, kept with revisions from 1 Apr 2026, when Upstox's history starts. It sits on the Market screen with a flows chart; the Today screen's strip and live quotes wait for the feed (item 26). The next RBI date waits on Kushagra's decision on RBI, and the strip says so.
- **Built (21 Nov 2026): Nifty 50 P/E against its own history, from files downloaded by hand.** niftyindices.com's terms forbid automated collection without written consent (read 21 Nov 2026), so AlphaPulse never fetches it. Kushagra downloads the P/E, P/B and Div Yield history from its Historical Data page, a year per request, and uploads the CSVs on Research → Market or with `alphapulse market nifty-pe import`. Each raw file is kept, each day is stored once per index, an overlapping file adds only new days and replaces a day whose values changed (audited), and each refused line is listed with its reason. Market and Today show the latest P/E with its date, its percentile and median over the whole stored history and over 10 and 5 years once the history reaches that far, with P/B and dividend yield beside it, each opening its working, and say when the latest day is over 7 days old.
- No sentiment score in v1. Option metrics (PCR, max pain) are left out, since F&O is out of scope.

**Approved on 23 Nov 2026.** Research Library puts research first on Today. Nifty 50 is the sole headline index on Today and Market, and the sole market-strip index in daily ingestion and live subscriptions. Nifty 500 remains the internal research benchmark.

## Upstox API versions

Upstox is part-way through moving from v2 to v3. Neither version alone covers everything, so AlphaPulse uses both, preferring v3.

AlphaPulse calls Upstox with plain `httpx2`, not the official `upstox-python-sdk` (decided 19 Nov 2026, PR #38). The SDK parses prices into floats, keeps its order classes one attribute away from the read APIs, and has a generic `call_api` that goes around any allowlist. `alphapulse/upstox/client.py` holds the allowlist in one transport every request passes: GET only, listed routes only, no redirects, and the token only on `api.upstox.com`. The market data feed may still use the SDK's protobuf module to decode frames.

| Area | Version to use | Why |
|---|---|---|
| Historical candles (daily and intraday) | **v3** | v2 deprecated (30 Jun 2025). v3 adds custom intervals; daily from 2000, minutes from 2022 |
| Intraday candles | **v3** | v2 deprecated |
| LTP and OHLC quotes | **v3** | v2 deprecated |
| Full market quote | **v3** | Adds closing-auction fields |
| Market data WebSocket | **v3** | v2 feed was shut down on 22 Aug 2025 |
| Fundamentals (8 endpoints) | v2 | Only version that exists |
| News | v2 | Only version that exists |
| Market holidays, timings, status | v2 | Only version that exists |
| FII/DII analytics | v2 | Only version that exists |
| Instruments | JSON file | Not versioned; the CSV file is being deprecated |

- **WebSocket limits on the standard (free) plan:** 2 connections per user; up to 5,000 instruments in LTP mode or 2,000 in full mode on one connection. Far more than AlphaPulse needs.
- **REST limits:** 50 per second, 500 per minute, 2,000 per 30 minutes per user. The rate bucket is set to half of that.
- **Guarding against more deprecations:** the market data port hides versions from the rest of the app. A weekly job reads Upstox's announcements page, and any new deprecation notice raises a data-health alert.

## Screens

| Screen | In v1 | Notes |
|---|---|---|
| Today | Yes | Latest research run, portfolio value and day change, Nifty 50, open suggestions and data health. |
| Holdings | Yes | Stocks, funds, and gold and silver together; lots, XIRR, weights, reconciliation badge, "estimated" badge on SIP units. |
| Watchlist (live) | Yes | Live tiles from the Upstox WebSocket, with a "stale since" marker. Short-term positions show stop and distance to it. |
| Suggestions | Yes | Inbox of suggestions with full detail, plus the journal. |
| Rules | Yes | Rule editor, labelled presets, and a Proposals tab with backtest results. |
| Tax lot desk | Yes | Sell preview and realised gains for the year. |
| Dossier (stock, ETF or scheme) | Yes | Chart with chosen indicators, Upstox fundamentals and shareholding with sector benchmark, news from the last 7 days, lots, suggestions, thesis notes. |
| Import | Yes | CAS upload, trade history upload, manual lot and corporate-action entry. |
| System | Yes | Jobs, connections, rate limits, WebSocket, raw data, notification log, audit log. |
| Settings | Yes | Tax profile, indicator defaults, channels, tokens, "revoke and stop" button. |
| Funds (fund explorer) | Yes (item 29) | Category, tax class, TER and rolling returns, with a scheme sheet. Exit load card on the scheme sheet (built 21 Nov 2026). SIP calculator and overlap later. |
| Screener | Later | Fundamental and technical filters on Upstox data, editable thresholds. |
| Macro and news | Yes | Macro strip on Today; a Market screen with the full macro series; a News feed for holdings and watchlist plus official RSS. |
| Research | After Phase 2 | Macro themes, review queue, sector scoreboard, universe screen, candidate board. See `docs/plan-research-funnel.md`. |

## Security for the API keys

- **No order code exists.** Each provider wrapper exposes an allowlist of read methods. A CI test fails if any order method is referenced. The Upstox Analytics Token cannot place orders at all.
- **Groww TOTP is the risky credential.** It is stored (Kushagra's decision) and is the only secret in the app that can mint an order-capable token. It lives only in `worker`'s secret mount, codes are generated in memory, and a login outside the expected schedule raises a Telegram alert.
- **Storage:** macOS Keychain on the Mac; a `sops` + `age` encrypted file mounted only into `worker` on the VPS. Never in the repo or `.env`. `gitleaks` runs pre-commit and in CI.
- **Isolation:** `api` and the frontend never see secrets. Tokens are encrypted at rest in Postgres.
- **Logs and the raw data viewer:** a redaction filter strips tokens, TOTP codes and `Authorization` headers everywhere, including responses shown in the UI.
- **Network:** no public ports on the VPS. Reached over Tailscale, plus a single-user login. Encrypted database backups that exclude secrets.
  - **Login, built (20 Nov 2026).** One password, set at a terminal with `alphapulse auth set-password` and stored as a salted scrypt hash in Postgres, so `api` still mounts no secret file. A login is a random 32-byte token in an `HttpOnly`, `SameSite=Strict` cookie (`Secure` by `AUTH_COOKIE_SECURE`); only its SHA-256 is stored. Sessions last 30 days from last use. Every `/api` route needs one except the auth state, login and logout; with no password set they answer 503 with what to run, never opening up. Five failed logins from one address in 15 minutes refuse that address until the oldest is 15 minutes old, counted in the database; other addresses are never refused, so a stranger cannot lock Kushagra out (25 Nov 2026). Every change needs the `X-AlphaPulse-CSRF: 1` header, which another site cannot send.
- **Rotation:** a runbook (revoke on Upstox and Groww, re-enrol), and a Settings button that wipes stored tokens and pauses broker jobs.

## Live watchlist (v1)

- **Feed process:** trading days only, from 15 minutes before the session opens to 35 minutes after it closes (09:00 to 16:05 IST on a regular day; a special session moves the window). The tail covers the post-close session: the snapshot captured on 21 Nov 2026 had trades stamped 15:59:39 and 16:00:00 IST. One Upstox WebSocket connection. Cap of 100 symbols (up to 50 holdings plus up to 50 watchlist names) plus the six market strip indices, in LTP mode, with full mode only for names on screen. Well inside the free plan's 5,000.
- **Built (22 Nov 2026): the feed and Redis (item 26).** Latest quotes in a Redis hash and channel, the feed's status for the System screen, healing from the subscribe snapshot. See PROGRESS for the keys and the known behaviour.
- **Flow:** ticks go to a Redis hash and pub/sub. `api` relays them to the browser over server-sent events, at most one update per symbol per second. The browser never calls Upstox directly.
- **Recovery:** reconnect with backoff (1, 2, 5, 10, 30 and 60 s). Upstox answers every subscribe, including one added to an open socket, with a snapshot of the latest values of its keys (observed 21 Nov 2026), so the reconnect itself fills the gap and no REST quote call is needed. Outside the window the feed connects once to fill a name Redis has no quote for. If ticks stop, tiles show "stale since hh:mm:ss" and the System screen shows the outage.
- **Rules:** tick rules and intraday bar-close rules run from the same stream. Bars are built in `feed` and written on close.
- **Budget:** a token bucket per Upstox rate-limit bucket, set to half the documented limit, shown live on the System screen.

## Build order (PR-sized)

**Phase 0: spikes.** Throwaway scripts; each ends in a short findings note.
1. Upstox: Analytics Token against quotes, history, fundamentals and the WebSocket; daily history depth; WebSocket subscription limits; fundamentals coverage for Kushagra's actual stocks; whether fundamentals need Upstox Plus; India VIX (`NSE_INDEX|India VIX`); FII/DII endpoint contents; News API on Kushagra's holdings.
2. Groww: TOTP live token test (list above); holdings payload; trade history depth.
3. AMFI: file format, publish times over three nights, history endpoint.
4. Parse one real CAS and one real Groww trade export.

**Phase 1: foundation and funds.**
5. Repo scaffold, Compose (Mac and VPS profiles), CI, `gitleaks`, redacting logger.
6. Core schema: reference, ledger, prices, ops and audit tables.
7. Job runner, `job_run` ledger, IST market calendar (NSE sessions and holidays).
8. Frontend shell, login, System screen (jobs and raw data viewer from day one).
9. AMFI NAV ingest with fixtures and checks; history backfill.
10. CAS import to transactions to FIFO lots, reconciled against the statement; SIP unit estimates.
11. Holdings and Today for funds; cash flows and XIRR; "how was this calculated" drawer.

**Phase 2: stocks.**
12. Secrets store; Upstox token handling and expiry reminders; Groww login built to the Phase 0 findings.
13. Read-only Upstox and Groww wrappers, rate buckets, error mapping, instruments sync and ISIN join.
14. Holdings sync, trade history import, equity lots, reconciliation.
15. Daily bars and backfill from Upstox; equity valuation; unified Holdings with allocation and weights.

**Phase 3: tax desk.**
16. `tax_rule`, `tax_profile`, scheme tax class, holding-period maths with property tests.
17. Sell preview API and Tax lot desk screen.
18. Corporate actions from Upstox with confirmation, lot adjustment, realised-gains report.

**Phase 4: rules, suggestions and notifications.**
19. Indicator module with golden tests.
20. Rule schema, engine, events, dedupe and cooldown.
21. Suggestions, Grok Bot webhook channel with the routine instruction draft, Telegram bot as fallback and for urgent copies, notification log.
22. Rule editor with labelled presets, Suggestions inbox and journal, position-size calculator.
22a. Rule proposals: generators, backtest on stored bars, Proposals tab, accept/edit/dismiss flow, weekly proposal digest to Grok Bot.
23. Fundamentals ingest and Dossier screen with sector benchmarks; fundamentals rules.
24. Macro strip, Market screen and News feed (Upstox VIX, indices, FII/DII, news; official RSS; Nifty valuation files).

**Phase 5: live watchlist and short-term book.**
25. Redis, watchlist model and screen.
26. Feed process (Upstox v3 WebSocket) with calendar, reconnect and snapshot healing.
27. Server-sent events stream and live tiles.
   - **Built (23 Nov 2026).** `GET /api/live` relays the feed's quotes from Redis as server-sent events: a snapshot, then changed quotes at most once a second per name, and the feed's health when it changes. The Market and Today index tiles and the Watchlist's Close and 1 day cells show the live trade, the last trade with stale since, or the close, each labelled. Holdings stay end of day for now. See PROGRESS for the known behaviour.
28. Tick rules, intraday bars, stop and trailing-stop suggestions.

**Phase 6: research depth.**
29. Fund explorer with TER ingest and rolling returns.
   - **Built (21 Nov 2026).** The `amfi_ter` job reads AMFI's scheme-wise TER workbook (the Excel download of its TER page) for each month of the last year not yet stored complete, and keeps each line's row of the month's latest TER date. The file names schemes by NSDL code and name, not AMFI code, so a line reaches stored schemes only where its name matches AMFI's scheme master file letter for letter and digit for digit; the rest are counted, never guessed. The `fund_metrics` job works out 1, 3 and 5 year rolling CAGR over month-end windows of the last 5 years, with the median, 10th and 90th percentiles, the latest point return and the share of windows above the median of the same category and plan. Research → Funds lists, filters and sorts live schemes; a scheme sheet shows the NAV line, the rolling returns and the TER history, each figure with its working. Rolling returns need NAV history, which only the per-AMC backfill brings. See PROGRESS.md.
30. Screener with editable thresholds.
31. Read-only AlphaPulse MCP server and the OpenAI dots channel, after a spike on MCP Events.

VPS deployment (Compose, Tailscale, encrypted backups, runbook) is one PR, landing before Phase 4 so suggestions are sent from an always-on machine.

**Phase R: research funnel.** Phases R0–R8 in `docs/plan-research-funnel.md`. They start after Phase 2 and can run alongside Phases 3–5.

## Verification

- **Phase 0:** findings notes exist; the Groww token question has a dated, observed answer; Upstox fundamentals are confirmed free or not.
- **Phase 1:** import a real CAS; units per folio match the statement; NAVs match AMFI's site for five spot-checked schemes; XIRR matches a spreadsheet for one fund; every job appears on the System screen.
- **Phase 2:** lot totals equal Groww's holdings for every ISIN; Upstox closes match the exchange's published close for five stocks; a search of the codebase finds no order method.
- **Phase 3:** sell previews match hand calculations for five cases: equity short-term, equity long-term across the ₹1.25 lakh line, a lot one day short of 12 months, a debt fund bought after 1 Apr 2023, and an ELSS lot still locked.
- **Phase 4:** replaying stored bars fires each preset exactly once per crossing; indicator values match a reference series; a test suggestion reaches Grok Bot and its detail page shows every input; with the Grok webhook key deliberately wrong, the same suggestion arrives on Telegram instead.
- **Phase 5:** pull the network mid-session and confirm the stale marker, the System screen alert, reconnect and snapshot heal.
- **Throughout:** unit tests on parsers with saved fixtures, CI green, `gitleaks` clean.

## Follow-up questions for Kushagra

None open for the dashboard. Round one and round two are answered (16 Nov 2026). New questions will come out of the Phase 0 spikes. Questions on the research funnel are listed at the end of `docs/plan-research-funnel.md`.
