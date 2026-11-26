# Mutual fund consensus workbook

Builds an Excel workbook of what every actively managed equity mutual fund scheme in India holds, one tab per SEBI category, with a month-on-month change matrix and a ranked list of the most widely held stocks. The ranked list is the starting universe for picking a 20-stock portfolio. It runs beside the top-down research funnel as a second, bottom-up method.

The command-line tools read from `.data/mf-consensus/` and write the workbook and the two files AlphaPulse ingests. AlphaPulse places no orders.

## Monthly run

AMCs publish each month's portfolios by about the 10th of the next month. For a new month, say November 2026:

1. Fetch what plain HTTP can reach into the store, from this folder:

```
uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-11
```

It prints the AMCs it could not reach, each with its portfolio page. Visit those once and save their files into `.data/mf-consensus/raw/<amc_slug>/2026-11/`. A file already in the store is never fetched again, so the command is safe to rerun. It also lists the seven AMCs that refuse the VPS; their files come from Kushagra's Mac (see [The seven AMCs from the Mac](#the-seven-amcs-from-the-mac)), so their folders are usually filled already.
2. Refresh AMFI's scheme list: download `https://www.amfiindia.com/spages/NAVAll.txt` to `.data/mf-consensus/NAVAll.txt`.
3. Parse both months, build and check, from this folder:

```
./run_month.sh ../../.data/mf-consensus 2026-11 2026-10
```

The script checks both months' parsed holdings and the finished workbook. Builds of one store take turns under a lock, so a rebuild the Mac asks for waits for a build already running.

The workbook lands in `.data/mf-consensus/out/mf-consensus-2026-11.xlsx`, and beside it `fund-consensus-2026-11.json`, the month as AlphaPulse reads it: every stock a diversified scheme held in either month, with its total weight, holders, change counts and the previous month's total, and the scheme counts. AlphaPulse's hourly `fund_holdings` job picks the file up, or `uv run alphapulse job run fund_holdings` takes it in at once. Beside it, when the month is compared with a previous one, goes `fund-scheme-changes-2026-11.json`: every scheme of every equity category read in both months, with each stock it held in either month, its status, both weights and the split-adjusted share change. The `fund_scheme_changes` job takes that one in, and a build with no previous month removes a stale one. Parsing caches each AMC's result, so a rerun only reads files that changed. `check_workbook.py` exits 1 when a hard check fails, and one of its checks is that no scheme repeats the previous month to the rupee.

4. For the Shortlist and Draft 20 tabs, export the app's company scores first and build again:

```
DATABASE_URL=postgresql://postgres@/<database>?host=<repo>/.data/postgres \
    uv run --project ../../backend python fundamentals.py --data ../../.data/mf-consensus --month 2026-11
uv run build_workbook.py --data ../../.data/mf-consensus --month 2026-11 --previous 2026-10
```

The database needs the `fundamentals` job's data and the current schema. Without `parsed/<month>/fundamentals.csv` the builder leaves those two tabs out.

## Sources and the store

Only two sources feed the holdings:

- Each AMC's own monthly portfolio disclosure, the statement SEBI requires it to publish. AMFI's portfolio disclosure page links to every AMC's copy.
- AMFI's `NAVAll.txt`, which names every scheme and its SEBI category.

No aggregator site is read, and each file is fetched once into the store. Kushagra allowed AMC sites as a source on 21 Nov 2026 ("You can visit the AMC's website, directly"), and asked that the files be stored so a run does not need a browser.

**The store** is `.data/mf-consensus/raw/<amc_slug>/<month>/`, with `raw/<amc_slug>/manifest.json` recording each file's address, size and SHA-256 and the AMC's portfolio page. Parsing, building and checking read only the store. `fetch_month.py --record` adds files saved by hand or unzipped to the manifests, and `--verify` fails when a stored file is missing, changed or in no manifest. `run_month.sh` runs both first.

**A new month** is fetched once by `fetch_month.py`, with plain HTTP and no browser, under the name `AlphaPulse/0.1 (private portfolio reader)`. It fetches a file only as the successor of one stored for the month before: the same name once dates, counters and ids are taken out, at an address that states the new month's end. It finds the address in two ways, both from what the manifest already holds: the address follows from the month (as HDFC's and Canara Robeco's do), or the AMC's portfolio page links to it. So it leaves alone the fortnightly files, factsheets and debt schemes a page also lists. It keeps a download only when it is a whole spreadsheet or zip whose bytes match no stored file, names it by its own name, and overwrites nothing. An AMC is reported reached only when every one of last month's files has a successor, and a rerun fetches only what is still missing.

**An earlier month** is fetched the same way, backward. A month needs the files of the newest month stored before it and of every month stored after it, and each file follows the nearest earlier month that has it, else the nearest later one. So `fetch_month.py --month 2026-08` with nothing stored before August follows September, July then follows August, and a file August could not get is still looked for in July from September. A new month has no later month, so it needs exactly last month's files, and a scheme the AMC closed is not wanted past the month after its last file. On the manifests of 25 Nov 2026 that leaves a fetch of November 2026 wanting the same 181 files at the same addresses as before; following every month within two months instead would have wanted 28 more, all of them September names that the AMC renamed in October. The cost falls on earlier months: a file renamed or a scheme launched in a later month is wanted back to January and never found, so its AMC stays on the visit list for those months. Each report line names the months its files followed, as `following 2026-08 for 12 and 2026-09 for 3`. Fetch one month at a time, newest first. Run back to January 2026 on 25 Nov 2026 with the older rule, it reached 15 to 20 AMCs a month and 145 to 219 equity schemes, and every stored file stated its folder's month. Rerun the same day with this rule, and with each other AMC's own listing called the way its manifest records, the store holds 38 to 40 AMCs a month for January to August and 436 to 474 equity schemes parse. At the end of that run the store still lacked the seven AMCs from the Mac, seven Bank of India months, and January and February for Canara Robeco. See the [26 Nov backfill](#vps-backfill-on-26-nov-2026) for the files reached on the next run. Until then May had been the thinnest month, because May's full and short names are the same word and its addresses were never predicted.

The fetcher needs a published file for a new scheme or a renamed file before it can follow that name. The workbook's Coverage tab lists what the build read. Each build also writes `out/coverage-<month>.csv` with one row per AMFI equity scheme, its diversified flag, its comparison status, and the reason for any gap. A read row names its source file and sheet. `coverage_notes.csv` records dated findings from AMFI and the AMCs. A gap without evidence stays `missing`.

Tested by fetching October 2026 into an empty store that knew only September: 20 of the 41 AMCs were reached, and every October file the store holds for those 20 came back byte for byte, with no other file fetched. `--check` repeats the address part of that test without downloading. The other 21 need one visit a month. Some renamed a file between the two months (Abakkus, AlphaGrep, Franklin Templeton, UTI) or added or dropped one (Aditya Birla Sun Life, Bandhan, NJ). The rest list files through a form, a script or a browser: Axis, Bank of India, Invesco, ITI, Jio BlackRock, JM Financial, Mahindra Manulife, Mirae, Quant, Quantum, SBI, Sundaram, The Wealth Company and Trust. Each `manifest.json` says how October's file was reached. In October that meant decoding the file list with the site's own script for Mahindra Manulife and JM Financial, and pressing the page's download button in a headless browser for Axis and ITI.

Seven AMC sites refuse the VPS address even in a browser. Kotak, Edelweiss, Bajaj Finserv, WhiteOak, Groww, Navi, and LIC come from Kushagra's Mac. The files land in `raw/<amc_slug>/<month>/`, and `--record` adds them to the manifests. September and October 2026 went in by hand on 23 Nov 2026. `fetch_month.py` skips HTTP for all seven AMCs and lists the ones whose month folders are empty.

### The seven AMCs from the Mac

`home_fetch/amc_fetch.py` runs on Kushagra's Mac at 08:30 on each day from the 8th to the 20th, from a LaunchAgent, for the month just ended. It asks the VPS over `ssh kushagra-vps` which of the seven have no file for the month yet, and opens only those AMCs' pages, each at most once a day for that month, in his installed Google Chrome. On each page it does what he does by hand: a tab or section, the year and month in a native dropdown or one the page's script draws, then a click on each file. It downloads nothing until the page lists every file the AMC needs, so a month not fully published, or a scheme renamed, costs no download. It keeps a download only when it is a whole xlsx or xls workbook, saves each under a name no other file has, and copies an AMC's files only when they are as many different files as the AMC needs, in one move into `raw/<slug>/<month>/`. A page that shows a bot check, a block or an error is recorded as blocked for that run; nothing retries it or tries to get past it, and the monthly reminder keeps naming that AMC.

launchd starts a run that the Mac slept through as soon as it wakes, which could open Chrome in the middle of a meeting. So a scheduled run that starts outside 07:00 to 11:00 local time opens nothing and records no visit, and the next morning's run tries again. A run started by hand is not held to that window.

What it takes per AMC, from `MANUAL_DOWNLOADS.md`: Kotak's consolidated SEBI workbook, LIC's Monthly Equity Portfolio, Edelweiss's, Bajaj Finserv's and Groww's consolidated monthly workbook, the 14 WhiteOak equity schemes' files, and Navi's Flexi Cap, Large & Midcap and ELSS Tax Saver Nifty 50 Index files. Fortnightly, half-yearly, debt and other schemes' files are never taken.

The hand-off to the build: files that land before the monthly run (09:30 IST on the 11th) are in that run. After storing files the Mac runs `run_month.sh --if-late <store> <month> <previous>` on the VPS, which decides under the build lock. It builds nothing before the month's first build, which takes every file. Once a build of the month has started, it rebuilds if any file for the month landed after that start, so a file that arrives while the monthly run is parsing is not missed. The `fund_holdings` job then replaces the month.

Install on the Mac, from a checkout of this repo (it needs uv, Google Chrome, and Tailscale up so `ssh kushagra-vps` works):

```
cd spikes/mf-consensus/home_fetch
./install-mac.sh
uv run amc_fetch.py --check
```

`--check` opens each page and prints what it would download, without downloading or asking the VPS anything, and records no visit, so the scheduled run that day still opens the page. `./install-mac.sh uninstall` removes the schedule. Each run appends a report to `~/Library/Logs/alphapulse-amc-fetch/<date>-<month>.txt`, with a screenshot of any page where a file was missing or a block showed, and a macOS notification says what was stored, which AMCs do not list the month yet and what could not be got. When a file is missing, the report lists the file links the page did show, which is what a fix to the AMC's rule needs.

The rules were written from the Wayback Machine's copies of each page and the file names in the store, without opening the live sites, which refuse the VPS. `home_fetch/fixtures/links.json` holds those links, and `test_amc_fetch.py` checks each rule picks exactly September's and October's files from them. `test_browser.py` drives the browser half against a local stand-in of the pages in headless Chromium. Least certain, because their lists appear only after script runs that the archive never captured: Kotak (a dropdown whose files load on choice), Edelweiss and LIC (a tab, then a form), and WhiteOak (buttons that save each file, possibly over several pages). The first `--check` on the Mac shows which rules hold.

For a file saved by hand, store the original consolidated workbook when the AMC publishes one. For LIC, use its Monthly Equity Portfolio workbook. The parser gives a tab only to schemes in AMFI's equity categories. For an AMC that publishes one file per scheme, such as WhiteOak or Navi, store only the files AMFI puts in an equity category.

### Backfill Kotak for January through August 2026

Open the checkout with this backfill code on the Mac. Run the fetcher once per month for Kotak and wait for the last report before rebuilding on the VPS.

```bash
cd spikes/mf-consensus/home_fetch
for n in 01 02 03 04 05 06 07 08; do
    uv run amc_fetch.py --month "2026-$n" --only kotak-mahindra --store-only
done
```

`--store-only` checks the date in each workbook before upload and leaves the rebuild to the VPS. The fetcher uses this mode automatically for months older than the latest disclosure month. The reports and screenshots are under `~/Library/Logs/alphapulse-amc-fetch/`. You can also download Kotak's original consolidated monthly workbook from its own site and copy it into `raw/kotak-mahindra/<month>/` in the permanent store.

For other historical runs, WhiteOak's January list excludes Consumption Opportunities and its January through July lists exclude Dividend Yield, based on their AMFI NAV histories. Navi's January through March list includes the original ELSS Tax Saver Fund and the Nifty 50 index scheme.

On the VPS, open the worktree with this backfill code and rebuild in order. Keep the store's `NAVAll.txt` so the comparison uses the same AMFI scheme categories. The rebuild runs the spike's spreadsheet readers with `python -I`.

```bash
cd spikes/mf-consensus
store="$HOME/code/alphapulse/.data/mf-consensus"
logs="$HOME/.cache/mf-backfill"
mkdir -p "$logs"
nice -n 10 ./run_month.sh --through 2026-10 "$store" 2026-01 \
    > "$logs/rebuild-2026.log" 2>&1
```

After October completes, ingest the rebuilt files.

```bash
cd "$HOME/code/alphapulse/backend"
set -a
. "$HOME/.config/alphapulse/app.env"
. "$HOME/.config/alphapulse/worker.env"
set +a
uv run alphapulse job run fund_holdings
uv run alphapulse job run fund_scheme_changes
```

### VPS backfill on 26 Nov 2026

Bank of India's listing still returned HTTP 500 for page numbers 0, 1, 2, 3, and 5. The AMC's published workbook paths supplied all seven missing months. Canara Robeco's WordPress API returned the same results for several page and date filters. Its January and February workbook URLs use `Jan` and `Feb`. Its attachment API also supplied older ELSS and Infrastructure files.

The HDFC and HSBC file hosts supplied workbooks under older names. Tata's consolidated workbooks already held the ELSS scheme on sheet `TTSF96`, where the scheme was labelled Tata ELSS Fund through July. ICICI Prudential's January through July Pharma Healthcare and Diagnostics workbook uses the same `PHARMA` sheet ID as the later Healthcare Fund workbook. The parser maps both to the AMFI scheme.

AlphaGrep's Flexi Cap Fund first has an AMFI NAV on 13 Aug and the AMC first lists its August portfolio. Choice Large & Mid Cap's first AMFI NAV is 6 Nov and the AMC's portfolio list through October has only its ETFs, index funds, and overnight fund. Carnelian's scheme page dates Small Cap's allotment to 5 Nov. These schemes have no expected portfolios before launch.

Capitalmind's April and May statements mark four Vedanta demerger holdings as unlisted. AMCs assigned them different fair values. `unlisted_equity.csv` records the four ISINs for those two months so the exchange-price check can use the securities that have a common quote. The holdings keep the values the AMCs disclosed.

Kushagra supplied 160 January through August workbooks from the Mac. Every workbook matched the month end in its folder. The manifest records the original bytes and the date received.

| AMC | Workbooks stored |
|---|---:|
| Bajaj Finserv | 8 |
| Edelweiss | 8 |
| Groww | 8 |
| LIC | 8 |
| Navi | 24 |
| WhiteOak Capital | 104 |

Kotak is the remaining gap among the Mac-only AMCs. The recurring AMC reminder checks the most recently closed month. The coverage CSVs list the historical gaps.

#### Live database coverage before and after

Each cell shows the live database count before the backfill and after it. January has no previous month.

| Month | Diversified read (of 333) | Equity compared (of 589) | AMCs compared / not compared |
|---|---:|---:|---:|
| 2026-01 | 241 → 297 | — | — |
| 2026-02 | 243 → 299 | 436 → 517 | 38 / 12 → 46 / 4 |
| 2026-03 | 255 → 303 | 441 → 525 | 38 / 12 → 46 / 4 |
| 2026-04 | 250 → 299 | 451 → 527 | 39 / 11 → 46 / 4 |
| 2026-05 | 263 → 305 | 452 → 528 | 39 / 11 → 46 / 4 |
| 2026-06 | 258 → 307 | 459 → 535 | 39 / 11 → 46 / 4 |
| 2026-07 | 258 → 308 | 461 → 539 | 39 / 11 → 46 / 4 |
| 2026-08 | 266 → 314 | 462 → 539 | 39 / 11 → 46 / 4 |
| 2026-09 | 327 → 327 | 474 → 548 | 40 / 10 → 47 / 3 |
| 2026-10 | 328 → 328 | 580 → 580 | 48 / 2 → 48 / 2 |

September compares 314 diversified schemes with August. October's consensus SHA-256 is `642eb712f894d9b7a400a5fdb1385a92c46a5d3996a7f948878efe77c05961bb` before and after the rebuild.

## How it works

| File | What it does |
|---|---|
| `fetch_month.py` | Fetches a new month's files into the store over plain HTTP, records and verifies the store, and lists the AMCs that need a visit. |
| `home_fetch/amc_fetch.py` | Runs on Kushagra's Mac: downloads the seven blocked AMCs' files in his Chrome and copies them to the VPS store. `install-mac.sh` schedules it. |
| `home_fetch/test_amc_fetch.py` | Tests each AMC's rule against archived links, the month and visit logic, the spreadsheet check and the copy to the store. Run `uv run --with pytest pytest test_amc_fetch.py` in `home_fetch/`. |
| `scheme_master.py` | Reads AMFI's NAV file into one row per scheme with its category tab. |
| `sheets.py` | Reads xlsx, xls, xlsb, csv and HTML-table files as plain rows, one sheet at a time. |
| `portfolio.py` | Finds each portfolio statement on a sheet by its ISIN header row and keeps the equity rows. |
| `matching.py` | Matches the scheme named above a statement to AMFI's scheme list for that AMC. |
| `parse_portfolios.py` | Runs the three above over every file for a month and writes `parsed/<month>/holdings.csv` and `sheets.csv`. |
| `consensus.py` | Classifies each holding as Added, Increased, Reduced, Removed or Held against the previous month, and builds both app files. |
| `app_files.py` | Writes the two month files AlphaPulse reads, each in one step. |
| `fundamentals.py` | Exports the app's within-sector company scores by ISIN, with each missing metric and the app's reason. It only reads the database. |
| `selection.py` | Scores the base list on ownership and fundamentals, and gives the draft 20 only when every stock in the running has all its metrics. |
| `build_workbook.py` | Writes the workbook, the scheme coverage CSV, and the month files AlphaPulse ingests. |
| `check_workbook.py` | Checks coverage and the arithmetic, and reads the finished workbook back. |
| `overrides.csv` | Names the scheme for a sheet the matcher cannot place. `-` skips a sheet. |
| `test_mf_consensus.py` | Tests for parsing, matching, change classification, selection and the fetcher's date logic. Run `uv run --with pytest pytest test_mf_consensus.py`. |

A row counts as equity when its ISIN is an Indian equity share (`INE` or `IN9`, security type `01`) or a foreign share listed under an equity heading. Debt, money market, derivatives, REITs, InvITs and mutual fund units are left out.

A scheme belongs to a tab when AMFI lists it under that equity category. Index funds, ETFs, hybrid funds and funds of funds have no tab.

## Reading the change matrix

Changes compare share counts, so a price move alone does not show as a change. A scheme that held 1,000 shares and now holds 1,200 shows Increased. A change under 1% of the shares shows Held. When most holders of a stock show the same share multiple, the builder treats it as a split or bonus and adjusts for it. When a company's ISIN changes between months, the builder treats the old and new ISIN as one stock.

## The draft 20

The base list is every stock in the top 25 of at least one diversified category by total weightage. The Shortlist tab scores each on two things, 0 to 100 within the list:

- Ownership: how many schemes hold it, how large the average position is, and the share of holders who bought more this month.
- Fundamentals: the app's Tier A company score (`alphapulse.companies`), a Z against the stock's own sector.

The draft takes stocks held by at least 10% of schemes that sit at or above their sector's median on fundamentals, ranks them by the average of the two scores, allows six names per NSE industry group, and weights them equally. The rule is in `selection.py`.

**No recommendation on partial data.** Kushagra's rule of 21 Nov 2026: a recommendation is given only once the data has all the metrics for an informed decision. So a stock gets a fundamentals score only when it has every Tier A metric its sector's set weighs, and the draft is withheld altogether while any stock that clears the ownership screen lacks one. A ranking that drops the stocks it cannot measure would leave them out for lack of data and not on merit. While withheld, the Draft 20 tab shows what is missing, for which stocks, with the app's own reason for each, and no `draft-20-<month>.csv` is written.

On 23 Nov 2026 the draft is withheld. All 90 stocks in the running lack a metric. 89 lack the promoter holding change, which no company has until the December 2026 shareholding pattern is stored in January 2027, and 70 of them lack nothing else. The other one is outside the Nifty 500 and has no fundamentals on file.

18 lack EPS growth. On 21 Nov 2026 it was 32 of 93, 20 of them because their share count rose in a way no stored bonus or split explained. An NSE corporate actions file for 2023 to November 2026, imported into the app before the export of 23 Nov 2026, states the older bonuses and splits and gave 12 of those 20 their EPS growth back. Of the 18 left:

- 6 still show a rise in share count that no stored bonus or split explains: a merger, a large issue, or a profit figure that includes minority interests.
- 1 has a split that cannot be placed in a year.
- 7 have a diluted EPS that is not positive at both ends of the three years, so no growth rate exists for them.
- 2 have no diluted EPS for a period the metric needs.
- 1 has no two consecutive years of statements, and 1 has a newest year more than 18 months old.

So when the promoter holding change arrives in January 2027, 20 stocks would still be waiting: these 18, one that lacks cash conversion, and the one with no fundamentals on file. The Draft 20 tab names each with the app's reason.

The rule counts Tier A metrics only. It does not count valuation or the Tier B sector KPIs (net interest margin and NPAs for banks, for example), which the app has no value for yet. The tab lists them beside each stock.

Decided on 23 Nov 2026: the promoter holding change stays required, so the first draft is January 2027 at the earliest. Valuation must also be on file for each name a draft lists (its P/E against its own history or a reverse DCF), shown beside the pick and never used to drop one. `selection.py` does not check valuation yet: add it to the export and the rule before the first draft is given. The Tier B KPIs stay outside the rule and are listed as not checked.

## Known limits

- A scheme whose file could not be downloaded or matched is absent. The Coverage tab lists every scheme in AMFI's list with its status. For October 2026 it is 8 of 589: two HDFC schemes whose files were not found, two with no October portfolio yet (Carnelian Small Cap, Choice Large & Mid Cap), three AMFI still lists but whose AMC publishes no portfolio (HDFC Long Term Advantage Plan, Tata Quant Fund, Navi ELSS Tax Saver Fund, whose last NAV in AMFI's file is 10 Apr 2026), and ICICI Prudential US Bluechip Equity Fund, whose foreign stocks the parser does not pick up.
- A scheme's equity can be a small part of it. WhiteOak Capital Dividend Yield Fund's file states 24% in listed shares and most of the rest in REITs and InvITs, which are left out, so the check prints it as outside 40 to 102% without failing.
- Industry labels come from the AMCs and differ slightly between them. The workbook shows the label most schemes use for the stock.
- Disclosures are month-end snapshots. Trades inside the month do not show.
- Fundamentals cover the Nifty 500 only. A base-list stock outside it shows "Waiting for data: no fundamentals on file", and it withholds the draft like any other.
