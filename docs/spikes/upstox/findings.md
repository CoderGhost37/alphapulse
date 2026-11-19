# Upstox Analytics Token spike (Phase 0 item 1, funnel R0 item 1)

Date: 19 Nov 2026 IST. Run from 14:27 to 15:20 IST on the VPS, whose address is not registered with Upstox as a static IP. About 2,400 GET requests and three WebSocket sessions, all sequential. REST calls were spaced 0.25 to 1 second apart, under half the documented 50 per second, and the Nifty 500 sweep ran at one call per second.

Labels: **observed** means seen in a response today. **inferred** means worked out from what was seen. **docs** means read in Upstox's developer documentation today (`upstox.com/developer/api-documentation/<page>.md`) and not tested.

The throwaway scripts and raw responses were kept in the branch worktree's gitignored `.data/` and were deleted with it at merge, so the counts below are the record. Rerunning the spike rebuilds them. Nothing in the repo carries the token.

## Answer

Factors 4 (relative strength) and 6 (breadth) can be built from this token today. Daily bars go back to 2000 for old stocks and to the listing day for new ones, the full Nifty 500 joins to instrument keys by ISIN, and NSE's sector indices are in the instrument file. Factors 3 (earnings momentum) and 5 (valuation) can only be built in part. The fundamentals endpoints answer for all 500 names with no Plus error, and they give TTM revenue and profit (499 of 500) and each company's market cap (500 of 500). But every statement stops at **4 periods**: 4 quarters and 4 years. So TTM growth against a year earlier, the change in TTM from last quarter, and a 10-year valuation history cannot come from Upstox on day one. They have to come from snapshots AlphaPulse stores each quarter, from another source, or from a weaker stand-in such as annual growth. Factor 7 (foreign flows by sector) is not in Upstox. FII and DII flows are market-wide only, and per-stock FII holding has 4 quarters. One caveat on cost: the token's own claims say `isPlusPlan: true`, so this spike cannot show that fundamentals work on a free account. The docs list fundamentals among the APIs the free token reaches without a static IP.

## 0. WebSocket, market data feed v3 (observed, 14:28 to 14:33 IST, NSE open)

- `GET /v2/market/status/NSE` returned `200`, `NORMAL_OPEN`.
- `GET /v3/feed/market-data-feed/authorize` returned `200` with `authorized_redirect_uri` (a `wss://wsfeeder-api.upstox.com/...` URL carrying a one-time code). Connecting to that URI directly was refused with HTTP `401`, with and without an `Authorization` header. Connecting to `wss://api.upstox.com/v3/feed/market-data-feed` with the bearer header, as the official SDK does, and following the redirect worked every time. The docs say the client must follow the redirect.
- Messages are protobuf `FeedResponse` frames, decoded with `MarketDataFeedV3_pb2` from `upstox-python-sdk`. The first frame is `market_info` with every segment's status (`NSE_EQ: NORMAL_OPEN`). The second is a snapshot of the subscribed keys. Then `live_feed` frames.
- Subscribe frame: binary JSON `{"guid", "method": "sub", "data": {"mode", "instrumentKeys"}}`. `change_mode` and `unsub` worked. Close code `1000` on a clean disconnect.

| Run | Keys | Duration | Frames | Frame rate | Notes |
|---|---|---|---|---|---|
| `ltpc` | Nifty 50, India VIX, RELIANCE, HDFCBANK, TCS | 40 s | 402 | 10.05 per s | Nifty 50 in 401 frames, VIX 81, RELIANCE 78, HDFCBANK 77, TCS 18 |
| `full` (after `change_mode`) | same 5 | 40 s | 402 | 10.05 per s | `requestMode` echoed as `full_d5` |
| `ltpc` | all 501 rows of the Nifty 500 CSV | 20 s | 202 | 10.1 per s | updates for 501 distinct keys, 5,723 key updates in all. The dummy row's key was not rejected. |
| `full_d30` | RELIANCE | 6 s | | | 30 depth levels per side |
| `option_greeks` | 2 stocks | 5 s | 7 | | accepted on cash equity keys |

The feed batches: about 10 frames a second, each carrying every key that changed.

Decoded fields:

- `ltpc`: `ltp`, `ltt` (epoch ms), `ltq` (stocks only), `cp` (previous close).
- `full` for a stock (`marketFF`): `ltpc`, `marketLevel.bidAskQuote` (5 levels of `bidQ`, `bidP`, `askQ`, `askP`), `marketOHLC.ohlc` with a `1d` and an `I1` (one minute) candle including `vol`, `atp`, `vtt` (volume traded today), `tbq`, `tsq`, `optionGreeks` (empty), `casEligible`.
- `full` for an index (`indexFF`): `ltpc` and `marketOHLC` only. No volume.

Limits (docs): 2 connections per user, 5,000 keys in `ltpc` alone, 2,000 in `full` alone, and lower combined limits (2,000 and 1,500) when modes are mixed. Under Upstox Plus: 5 connections and `full_d30` for 50 keys. `full_d30` worked here because the token is a Plus token (inferred from its claims). No limit error was hit, since no test went near a limit.

## 1. Quotes (observed, during market hours)

Four keys (Nifty 50, India VIX, RELIANCE, HDFCBANK) per request:

| Request | Status | Fields per key |
|---|---|---|
| `GET /v3/market-quote/ltp?instrument_key=...` | 200 | `last_price`, `cp`, `ltq`, `volume`, `instrument_token` |
| `GET /v3/market-quote/ohlc?instrument_key=...&interval=1d` | 200 | `last_price`, `live_ohlc` (with `volume`, `ts`), `prev_ohlc` (null intraday), `instrument_token` |
| `GET /v3/market-quote/quotes?instrument_key=...` | 200 | 27 fields, including `ohlc`, 5-level `depth`, `volume`, `average_price`, `prev_close_price`, `net_change`, `year_high`, `year_low`, circuit limits, closing-auction fields |
| `GET /v2/market-quote/quotes?instrument_key=...` | 200 | the same set without the closing-auction fields, `year_high` or `year_low` |

- **Response maps are keyed `EXCHANGE:SYMBOL`** (`NSE_EQ:RELIANCE`, `NSE_INDEX:India VIX`), not by instrument key. The instrument key comes back in `instrument_token`, and the wrapper must map through it.
- **500 keys per request.** 500 Nifty 500 keys returned 499 entries on both LTP and full quote. The missing one is `DUM545A01024`, the CSV's "Dummy HEG Ltd." row, which is not a real listing. 501 keys returned `400` with `UDAPI100043` (LTP) and `UDAPI100042` (full quote), "Data of only 500 instrument keys can be requested in single API call".
- Indices return `volume: 0` or null and empty depth.

## 2. Historical candles (observed)

All through `GET /v3/historical-candle/{key}/{unit}/{interval}/{to}/{from}`. A candle is `[timestamp IST, open, high, low, close, volume, oi]`, newest first.

| Instrument | Request | Rows | Oldest | Newest |
|---|---|---|---|---|
| RELIANCE | days, 3 decade-sized calls | 2,479 + 2,476 + 1,729 | 2000-01-03 | 2026-11-18 |
| NIFTY 50 | days, 3 calls | 2,479 + 2,476 + 2,504 | 1996-11-20 (oldest asked for) | 2026-11-18 |
| India VIX | days, 3 calls | 2,478 + 1,903 + 0 | 2009-03-02 | 2026-11-18 |
| Hyundai Motor India (listed Oct 2024) | days from 2024-01-01 | 515 | 2024-10-22 | 2026-11-18 |
| Groww (listed Nov 2025) | days from 2024-01-01 | 253 | 2025-11-12 | 2026-11-18 |
| RELIANCE | weeks from 2000-01-01 | 1,403 | 2000-01-03 | |
| RELIANCE | months from 2000-01-01 | 323 | 2000-01-01 | |
| RELIANCE | 1 minute, Jan 2022 | 7,500 | 2022-01-03 09:15 | 2022-01-31 15:29 |
| RELIANCE | 1 minute, Dec 2021 | 0 | | |
| RELIANCE | 30 minutes, one quarter | 796 | 2026-08-20 | 2026-11-18 |
| RELIANCE | 1 hour, Q1 2022 | 427 | 2022-01-03 | 2022-03-31 |

- **Range limits.** Days: a request longer than 10 years returns `400 UDAPI1148 Invalid date range` (2016-11-01 to 2026-11-19 failed, 2016-11-20 to 2026-11-19 worked). One minute over two months fails the same way. A `from` of 1990-01-01 fails for weeks and months, while 2000-01-01 works. With no `from`, days returns the last 10 years (2,480 rows). Docs: minutes and hours from January 2022; days, weeks and months from January 2000; 1 month per request for 1 to 15 minute candles and 1 quarter above that.
- **Today's bars** are not in the historical endpoint during the session (the newest is yesterday). `GET /v3/historical-candle/intraday/{key}/minutes/1` returned `200` with 317 one-minute candles, 09:15 to 14:31, for RELIANCE, NIFTY 50 and India VIX.
- **Adjusted prices (inferred).** RELIANCE closes at 235.30 on 2016-11-18 against 1,363.00 on 2026-11-18, with no jump around its September 2017 bonus. That looks like a series adjusted for bonuses and splits. Not checked against an exchange file.
- India VIX daily timestamps before 2018-11-30 are stamped `09:15:00`, later ones `00:00:00`. The day is right either way, so the parser should use the date part only.
- Indices carry `volume: 0`.

## 3. Instruments and the ISIN join (observed)

- `https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz`: `200`, 2,255,813 bytes gzipped, `Last-Modified: Wed, 18 Nov 2026 23:51:25 GMT` (05:21 IST). 91,430 records: `NSE_FO` 44,249, `NSE_COM` 27,723, `NSE_EQ` 9,903, `NCD_FO` 9,416, `NSE_INDEX` 139.
- `NSE_EQ` fields: `segment`, `name`, `exchange`, `isin`, `instrument_type` (NSE series such as `EQ`, `BE`, `SM`, `SG`), `instrument_key` (`NSE_EQ|<ISIN>`), `lot_size`, `freeze_quantity`, `exchange_token`, `tick_size`, `trading_symbol`, `qty_multiplier`, `security_type` (`NORMAL`, `SME`, `PCA`, `RELIST`), `short_name` (2,019 of 9,903) and `cas_eligible` (218). **No industry or sector field.**
- `tick_size` is `10.0` for RELIANCE, so it is in paise (inferred).
- India VIX is `NSE_INDEX|India VIX`, `trading_symbol` `INDIA VIX`. The index list includes `Nifty 500` and NSE's sector indices (`Nifty Auto`, `Nifty Bank`, `Nifty IT`, `Nifty Pharma`, `Nifty FMCG`, `Nifty Metal`, `Nifty Realty`, `Nifty PSU Bank`, `Nifty Pvt Bank`, `Nifty Fin Service`, `Nifty Energy`, `Nifty Media`, `NIFTY HEALTHCARE`, `NIFTY CONSR DURBL`, `NIFTY OIL AND GAS`, `Nifty Chemicals`, `Nifty Cement` and more).

**Join.** The Nifty 500 CSV has 501 rows and 501 distinct ISINs. **500 of 501 join** to exactly one `NSE_EQ` record by ISIN, and for all 500 the `trading_symbol` equals the CSV `Symbol`. The one miss is `DUMMYHEG` (`DUM545A01024`, "Dummy HEG Ltd."), a placeholder row in NSE's file, not a company. No ISIN matched more than one record.

## 4. Fundamentals (funnel R0 item 1)

### Endpoints (docs, all tested)

All are `GET /v2/fundamentals/{isin}/...`, launched 11 May 2026. The docs list fundamentals among the Analytics Token APIs that need no static IP. No docs page for fundamentals mentions Upstox Plus.

| Path | Returns |
|---|---|
| `profile` | `company_profile` (text), `sector`, `sector_market_cap_inr`, `sector_market_cap_usd` |
| `key-ratios` | a list of `name`, `company_value`, `sector_value` (strings) |
| `income-statement?type=&time_period=&fs=` | `revenue`, `operating_profit`, `net_profit`, each a `history` of `value` (crore), `period` (`Sep 2026`) and `change` (against the previous period). `fs=true` adds an annual line-item `full_statement` (Revenue, Other Income, Total Expenses, PBT, Tax, PAT, EPS basic and diluted). |
| `balance-sheet?type=&time_period=&fs=` | a `history` of `total_asset`, `total_liability`, `period`. `fs=true` adds line items. `time_period=quarterly` came back as yearly. |
| `cash-flow?type=&time_period=&fs=` | `operating`, `investing`, `financing`. `fs=true` adds 11 line items. |
| `share-holdings` | `promoters`, `fii`, `other_dii`, `mutual_funds`, `retail_and_other`, each a quarterly `history` of percentages. No pledge figure. |
| `corporate-actions` | dividends, bonus, splits and rights with dates and amounts |
| `competitors` | each peer's `instrument_key`, profile, `sector` and market cap |

**`competitors` takes an instrument key, not an ISIN**, despite the docs. `GET /v2/fundamentals/INE002A01018/competitors` returned `400 UDAPI100011 Invalid Instrument key`. `GET /v2/fundamentals/NSE_EQ%7CINE002A01018/competitors` returned `200`. `profile` with an instrument key returns `400 UDAPI1206 Invalid ISIN`.

### Coverage across the Nifty 500 (observed, 14:35 to 15:13 IST)

One call per ISIN per endpoint for the 500 real names, in order, one call per second. Every one of the 2,286 calls returned `200`. No `429`, no Plus error, no static IP error.

| Call | Names called | 200 | With data | Notes |
|---|---|---|---|---|
| `profile` | 500 | 500 | 500 with a `sector` | |
| `key-ratios` | 500 | 500 | 500 | 473 get P/E, P/B, ROA, ROE, ROCE, Quick Ratio and EV/EBITDA. 26 banks get P/E, P/B, ROA, ROE, NIM, Net NPA and CASA instead. 1 (VOGL) lacks Quick Ratio. 23 have P/E at or below zero (loss makers). |
| `income-statement` quarterly consolidated | 500 | 500 | 464 | The 36 empty ones are companies without consolidated accounts |
| `income-statement` quarterly standalone | the 36 empty | 36 | 35 | Only CANHLIFE has neither |
| `share-holdings` | 500 | 500 | 500 | 495 have 4 quarters, 5 have 3 |
| yearly income statement, balance sheet, cash flow, corporate actions, competitors | every tenth name, 50 | 50 each | 45, 43, 43, 38, 50 | |

**Quarterly income: 499 of 500 have 4 quarters.** 479 end at Sep 2026, which is current. 20 are stale: AAVAS (Mar 2024), ENRIN, FIRSTCRY, KAYNES, MTARTECH and PTCIL (Jun 2026), FACT (Dec 2025), HDBFS and UCOBANK (Mar 2025), RAILTEL (Sep 2023), TATAELXSI (Mar 2015), TTML (Dec 2009), and 8 of the 9 insurers (GICRE, HDFCLIFE, ICICIGI, ICICILIFE, LICI, NIACL, SBILIFE, STARHEALTH) at Jun 2025. The ninth insurer, CANHLIFE, has none. The ingest must check the newest period and treat an old one as missing.

### History depth (observed)

- **Every statement returns at most 4 periods.** Quarterly is Dec 2025 to Sep 2026. Yearly is Mar 2023 to Mar 2026, and some companies end earlier (for example Mar 2021 to Mar 2024). Share holdings are the last 4 quarters.
- Undocumented `limit=12`, `periods=12`, `page_number=2` and `from=2020-01-01` were ignored (still 4 quarters).
- The `change` field on the newest quarter compares with the quarter before. RELIANCE's Sep 2026 revenue of 336,394 crore against 316,018 crore in Jun 2026 is the `+6.45%` shown. It is not a year-on-year figure.

### Market cap and TTM (observed and inferred)

- **`sector_market_cap_inr` is the company's own market cap, not the sector's**, despite its name and the docs. In all 76 Upstox sectors with more than one Nifty 500 member, the members have different values. The competitors list for RELIANCE shows six "Refineries" companies with six different values, from 203,346 crore (IOC) down to 21,143 crore. Cross-check: P/E times the sum of the last 4 quarters' net profit, divided by this field, has a median of 1.00, and 420 of 441 names fall within 10%. The value is in crore.
- TTM revenue and profit are the sum of the 4 quarters (inferred). That works for 479 names today, and for the 20 stale names only with stale data.

### Industry codes

`profile.sector` gives **105 distinct labels** for the 500 names, against 20 NSE industries in the CSV. It splits NSE's Financial Services (98 names) into Bank 25, NBFC 16, Finance 14, Housing Finance 10, Insurance 9, Investment 7, Asset Management 4, Stock/ Commodity Brokers 3 and smaller groups. That is close to the split the funnel plan wants. But it is not a clean refinement. 30 labels cross NSE industries, labels overlap (`Auto Ancillary` 11 and `Auto Ancillaries` 3, `Steel & Iron Products` and `Steel`), 29 labels have a single member, and some are wrong (`DVR` for COFORGE, FRACTAL, HEXT, SAGILITY and FIRSTCRY; `Power` for IEX). Treat it as a suggestion when Kushagra fills the editable sector table, not as the mapping.

## 5. India VIX (observed)

`NSE_INDEX|India VIX` works on LTP (16.85 at 14:32), OHLC, full quote and the WebSocket (81 ticks in 40 s). Daily history starts 2009-03-02. One-minute intraday works.

## 6. FII and DII (observed)

- `GET /v2/market/fii?data_type=NSE_EQ|CASH&interval=1D` returned `200` with 30 daily rows, 2026-10-07 to 2026-11-18. Each row has `time_stamp`, `buy_amount`, `sell_amount`, and contract and OI fields that are 0 for cash. `interval=1M` gave 8 rows, Apr to Nov 2026. FII also accepts `NSE_FO|INDEX_FUTURES`, `STOCK_FUTURES`, `INDEX_OPTIONS` and `STOCK_OPTIONS` (docs).
- `GET /v2/market/dii?...` has the same shape. Only `NSE_EQ|CASH` is accepted (docs).
- **The amounts are in crore**, not rupees as the docs say (inferred: the 18 Nov FII cash buy is 17,913.16).
- **`from` acts as an end date.** Each call returns the 30 trading days up to `from`. `from=2026-09-01` gave 2026-07-22 to 2026-09-01. `from=2026-06-01` and earlier returned nothing. So the daily history starts in mid 2026, and the store must keep its own history from now on.
- Market-wide only. Nothing per sector or per stock. Per-stock FII holding is in `share-holdings`.

## 7. News (observed)

- `GET /v2/news?category=instrument_keys&instrument_keys=<RELIANCE,HDFCBANK,GROWW>&page_size=5` returned `200`. `data` is a map from instrument key to items with `heading`, `summary`, `thumbnail`, `article_link` and `published_time` (epoch ms). `metadata.page` has `total_records` (6) and `total_pages`.
- RELIANCE alone had 2 items, 13 Nov to 18 Nov. All links point to `upstox.com/news/...`.
- 31 keys returned `400 UDAPI1193`, "maximum of 30 instrument keys per request".
- `category=holdings` returned `200` with 0 records from this non-static IP, while the holdings endpoint itself is refused here. Whether 0 means "no news" or "holdings not visible from this IP" is untested.

## 8. Market information (observed)

- `GET /v2/market/status/NSE` and `/BSE`: `NORMAL_OPEN` with `last_updated`.
- `GET /v2/market/holidays`: 22 entries, all in 2026. 16 `TRADING_HOLIDAY` with NSE closed, 4 `SETTLEMENT_HOLIDAY`, 2 `SPECIAL_TIMING` (1 Feb Budget Day, 8 Nov Diwali Laxmi Pujan). Each has `closed_exchanges` and `open_exchanges` with start and end epoch ms.
- `GET /v2/market/holidays/{date}` works for a past year (2025-10-21 returned the 2025 Muhurat session), but 2027-01-26 returned an empty list today. So next year's list appears only once Upstox loads it.
- `GET /v2/market/timings/{date}`: per-exchange session times. 2026-11-19 has NSE 09:15 to 15:30. 2026-11-08 shows NSE 14:20 to 15:30. 2027-01-04 already answers.
- This is an official broker API and fits `import_holiday_list`. The 2026 list was not compared with the app's stored calendar here.

## 9. Rate limits and static IP

- **Docs:** standard APIs allow 50 per second, 500 per minute and 2,000 per 30 minutes, enforced per API and per user. Responses carry no rate-limit headers.
- **Observed:** no `429` in about 2,400 requests. The heaviest run was 2,286 fundamentals calls over 38 minutes at one per second, spread over 9 endpoint variants.
- **Static IP:** these returned `401 UDAPI1221`, "permitted only when requested from the static IP configured in your account": `GET /v2/user/profile`, `GET /v2/portfolio/long-term-holdings`, `GET /v2/user/ip` and `GET /v3/user/get-funds-and-margin`. Everything else in this note worked from the Mac.
- The token is a JWT. Its `exp` claim is 2027-09-03 and its `iat` 2026-09-02, so expiry reminders can read the date from the token itself. Its claims also include `isPlusPlan: true`.

## Not tested, and why

- **Whether fundamentals need Plus.** This token is a Plus token, so a free account could behave differently. The docs do not tie fundamentals to Plus. Only a free account's token would settle it.
- **WebSocket subscription limits.** Nothing near 2,000 or 5,000 keys was tried, and a second connection was not tested.
- **News on Kushagra's holdings.** The `holdings` category returned 0 items, and holdings are behind the static IP. Run it again from the VPS once its IP is whitelisted.
- **Yearly statements, balance sheet, cash flow, corporate actions and competitors** were called for 50 names, not all 500.
- **Daily history for all 500 names.** Depth was checked on RELIANCE, Hyundai, Groww, NIFTY 50 and India VIX only.
- **Price adjustment** for splits and bonuses is inferred from RELIANCE, not checked against an exchange file.

## What this means for the build

- **Main plan 12 (token handling):** the token works without a static IP for everything AlphaPulse reads. Read the expiry from the JWT `exp` claim for the 14, 3 and 1 day reminders. Treat `UDAPI1221` as "needs the static IP", not as a bad token.
- **Main plan 13 (wrappers, rate buckets, instruments, ISIN join):** batch quotes in groups of 500 and map responses through `instrument_token`. Fundamentals take an ISIN, while `competitors` takes an instrument key. Pace calls without headers to guide it. The daily `NSE.json.gz` sync joins 500 of 500 Nifty 500 names by ISIN and should skip NSE's dummy row. Open the WebSocket on `wss://api.upstox.com/v3/feed/market-data-feed` with the bearer header and follow the redirect.
- **Main plan 15 (daily bars and backfill):** backfill daily candles in 10-year windows from 2000 (indices go earlier). Recent listings start at their listing day. Take today's bars from the intraday endpoint, and use the date part of the timestamp only.
- **Factor 3, earnings momentum:** TTM revenue and profit per company are available for 479 names today (499 counting stale ones). TTM growth against a year earlier needs 8 quarters and the change from last quarter needs 5, and Upstox gives 4. Store every quarterly snapshot from now. Until then, either use annual growth from the yearly statements (Mar 2025 to Mar 2026) or leave the factor out and let the weights rescale. A snapshot stored after the Dec 2026 results gives the 5th quarter.
- **Factor 4, relative strength:** fully buildable from daily bars and the `Nifty 500` index, with NSE sector indices as the cross-check.
- **Factor 5, valuation:** today's aggregate earnings yield (Σ TTM profit ÷ Σ market cap) is buildable for all names, using the profile's misnamed market cap field. The 10-year own history is not. Earnings go back 4 years at most, and Upstox gives no share count for a past market cap. Store quarterly from now, find another source of history, or shorten the window and say so on the Sectors screen.
- **Factor 6, breadth:** fully buildable from daily bars (the 200-day average and its 1-month change).
- **Factor 7, foreign flows:** not from Upstox, so stay with NSDL. The FII/DII endpoints suit the macro strip, with daily history kept by AlphaPulse from now.
- **Sector taxonomy:** use `profile.sector` to suggest the Financial Services split and to prefill the editable table, then have Kushagra correct it. Do not adopt it as is.
- **Tier A and B metrics:** key ratios already give banks NIM, Net NPA and CASA, which covers part of the Tier B bank KPIs. Promoter pledge is not in `share-holdings`.
