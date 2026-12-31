# Data sources

Every outside service that AlphaPulse reads from or sends to. The app does not scrape. A source that is not on this page needs Kushagra's decision before any code fetches it.

The job names are the keys of `JOBS` in `backend/src/alphapulse/jobs/registry.py`. `PROGRESS.md` holds the measured quirks of each source, in the section "Gotchas learned the hard way".

## Sources that a job reads

| Source | What the app reads | Job | Code |
|---|---|---|---|
| Upstox, public file | Every NSE listing and index. | `upstox_instruments` | `backend/src/alphapulse/upstox/catalogue.py` |
| Upstox API, with the read-only Analytics Token | Daily bars from 2000. | `daily_bars` | `backend/src/alphapulse/upstox/bars.py` |
| | NSE holidays and special sessions. | `upstox_holidays` | `backend/src/alphapulse/upstox/holidays.py` |
| | Statements, shareholding and corporate actions of the Nifty 500. | `fundamentals` | `backend/src/alphapulse/upstox/fundamentals.py`, `backend/src/alphapulse/upstox/statements.py`, `backend/src/alphapulse/upstox/corporate_actions.py` |
| | FII and DII flows in the cash market. | `fii_dii` | `backend/src/alphapulse/upstox/fii_dii.py` |
| | News headings, summaries and links. Never the article. | `news_upstox` | `backend/src/alphapulse/news/jobs.py`, `backend/src/alphapulse/upstox/news.py` |
| | The token's expiry, with one market status read. | `upstox_token_check` | `backend/src/alphapulse/upstox/token_check.py` |
| | The day's upper and lower circuit limits of the followed names, from the full quote route (`/v2/market-quote/quotes`): one request for all of them, counted, and at most 25 a trading day. | The `feed` process. | `backend/src/alphapulse/circuits.py`, `backend/src/alphapulse/upstox/client.py` |
| Upstox market data socket | Live quotes of the followed names, and closed minute candles of watchlist names. The `live_alerts` job reads the quotes the feed stored in Redis and asks Upstox for nothing. | The `feed` process. | `backend/src/alphapulse/upstox/market_feed.py` |
| Groww API | The demat's holdings. The app sends Groww its login and its holdings read, and nothing else. | `groww_holdings` | `backend/src/alphapulse/groww/sync.py`, `backend/src/alphapulse/groww/client.py` |
| AMFI | `NAVAll.txt`, with every scheme and NAV. | `amfi_nav` | `backend/src/alphapulse/amfi/nav_job.py` |
| | The scheme-wise TER workbook. On only where `AMFI_TER_ENABLED` is set. | `amfi_ter` | `backend/src/alphapulse/amfi/ter_job.py` |
| | NAV history, one AMC at a time, with a polite delay. | The command `alphapulse amfi backfill`. | `backend/src/alphapulse/amfi/backfill.py` |
| World Bank API | Growth, inflation and export series. | `macro_world_bank` | `backend/src/alphapulse/macro/jobs.py` |
| IMF Data API | World Economic Outlook series. | `macro_imf` | `backend/src/alphapulse/macro/jobs.py` |
| MOSPI API | IIP, CPI, WPI and quarterly GVA. | `macro_mospi_iip`, `macro_mospi_cpi`, `macro_mospi_wpi`, `macro_mospi_gva` | `backend/src/alphapulse/macro/jobs.py` |
| World Bank Pink Sheet | Monthly commodity prices. | `macro_pink_sheet` | `backend/src/alphapulse/macro/jobs.py`, `backend/src/alphapulse/macro/pink_sheet.py` |
| FRED API, with Kushagra's key | US rates, the dollar index, Brent and the rupee. | `macro_fred` | `backend/src/alphapulse/macro/jobs.py` |
| Official RSS feeds of SEBI, RBI and PIB | Each item's heading, summary and link. Never the page. RBI's feeds are on only where `NEWS_RBI_FEEDS` is set. | `news_rss` | `backend/src/alphapulse/news/jobs.py`, `backend/src/alphapulse/news/feeds.py` |

## Sources that arrive as files

| Source | What | How it arrives |
|---|---|---|
| AMC websites | The monthly portfolio file of each scheme. Allowed since 21 Nov 2026 for these files only, fetched once a month into a store. | The monthly run in `spikes/mf-consensus/`. `spikes/mf-consensus/README.md` has the steps. The `fund_holdings` and `fund_scheme_changes` jobs then store each month's two files. |
| Seven AMCs that refuse the VPS | The same monthly files, for Kotak, LIC, WhiteOak, Edelweiss, Bajaj Finserv, Groww and Navi. | `spikes/mf-consensus/home_fetch/amc_fetch.py` downloads them from Kushagra's Mac. Use `--store-only` for historical uploads, then rebuild in month order using the spike's README. |
| Groww, trade export | His stocks trades, as an XLSX that he downloads. | Uploaded on Portfolio, or `alphapulse trades import`. The import sends Groww nothing. |
| CAMS and KFintech, Detailed CAS | His mutual fund folios with every transaction since inception, as a PDF that CAMS emails him, locked with a password he chooses. Groww's API has no mutual fund endpoint. | Uploaded on Portfolio with its password, or `alphapulse cas import`. casparser reads it in a child process; the PDF and the password stay in memory and are never stored or logged. MF Central's CAS and the NSDL and CDSL statements are not read. |
| niftyindices.com | The Nifty 500 constituent list and the Nifty 50 P/E history. | Uploaded by hand. The site's terms forbid automated collection, so nothing in the app fetches from it. |
| AMFI | The market-cap list, twice a year. | Uploaded by hand, or `alphapulse universe caps`. |
| nseindia.com | The corporate actions CSV, for bonuses and splits older than Upstox lists. | Uploaded by hand, or `alphapulse corporate-actions import`. |
| Documents for the Sources library | PDFs that Kushagra uploads. | Uploaded through the API. |

`backend/src/alphapulse/suggestions/inputs.py` works out which recurring file is due, and the `suggestions` job reminds Kushagra in the inbox. Only the reminder for AMC portfolio files also goes to Telegram. When you add a manual input, first try to automate it within these rules. If that fails, add a reminder there.

## Services that the app sends to

| Service | What the app sends | Code |
|---|---|---|
| OpenAI | The text of a document that Kushagra marked as safe to send, under a monthly cap that Kushagra sets, US$10 by default. | `backend/src/alphapulse/extraction/openai_client.py` |
| Telegram | A short copy of each suggestion that `wants_telegram` picks. The messages name holdings. | `backend/src/alphapulse/telegram.py` |
| Grok Bot, Kushagra's routine | Each alert he left on for it, as signed JSON with the stock, its figures and a link to the app. The posts name holdings and his money. Only the URL he sets in `worker.env` receives them. | `backend/src/alphapulse/grok.py` |

## Not sources

- **mfscanner.com and mfcalc.getabundance.in.** mfscanner's terms forbid scraping and bulk extraction. Both sites compile the same AMC disclosures that the store already holds first-hand.
- **`rbidocs.rbi.org.in`.** It answers the VPS with a bot challenge, which is not to be bypassed. RBI's data files stay manual uploads.
- **niftyindices.com by any automated means.**

## Terms to keep in mind

- AMFI's terms give a personal, non-commercial right to use the site, and say "You shall not store electronically any significant portion of any part of the Site". Kushagra's deployment runs the TER job and the NAV backfill for one reader and redistributes nothing. The code defaults stay off.
- RBI's disclaimer asks for its permission to cache or deep-link its pages. The `news_rss` job keeps each feed item's heading, summary, date and link, and never the page. The code default stays off.
- The read-only Upstox token cannot place orders. Groww's token can, which is why `backend/tests/test_no_order_code.py` guards every Groww URL.
