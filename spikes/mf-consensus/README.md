# Mutual fund consensus workbook

Builds an Excel workbook of what every actively managed equity mutual fund scheme in India holds, one tab per SEBI category, with a month-on-month change matrix and a ranked list of the most widely held stocks. The ranked list is the starting universe for picking a 20-stock portfolio. It runs beside the top-down research funnel as a second, bottom-up method.

This is a spike. It runs from the command line, reads files from `.data/mf-consensus/` and writes a workbook there. Nothing in the app imports it, and it places no orders.

## Monthly run

AMCs publish each month's portfolios by about the 10th of the next month. For a new month, say November 2026:

1. Fetch what plain HTTP can reach into the store, from this folder:

```
uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-11
```

It prints the AMCs it could not reach, each with its portfolio page. Visit those once and save their files into `.data/mf-consensus/raw/<amc_slug>/2026-11/`. A file already in the store is never fetched again, so the command is safe to rerun.
2. Refresh AMFI's scheme list: download `https://www.amfiindia.com/spages/NAVAll.txt` to `.data/mf-consensus/NAVAll.txt`.
3. Parse both months, build and check, from this folder:

```
./run_month.sh ../../.data/mf-consensus 2026-11 2026-10
```

The script checks both months' parsed holdings and the finished workbook.

The workbook lands in `.data/mf-consensus/out/mf-consensus-2026-11.xlsx`. Parsing caches each AMC's result, so a rerun only reads files that changed. `check_workbook.py` exits 1 when a hard check fails, and one of its checks is that no scheme repeats the previous month to the rupee.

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

No aggregator site is read, and no fetcher runs on a schedule. Kushagra allowed AMC sites as a source on 21 Nov 2026 ("You can visit the AMC's website, directly"), and asked that the files be stored so a run does not need a browser.

**The store** is `.data/mf-consensus/raw/<amc_slug>/<month>/`, with `raw/<amc_slug>/manifest.json` recording each file's address, size and SHA-256 and the AMC's portfolio page. Parsing, building and checking read only the store. `fetch_month.py --record` adds files saved by hand or unzipped to the manifests, and `--verify` fails when a stored file is missing, changed or in no manifest. `run_month.sh` runs both first.

**A new month** is fetched once by `fetch_month.py`, with plain HTTP and no browser. It fetches a file only as the successor of one stored for the month before: the same name once dates, counters and ids are taken out, at an address that states the new month's end. It finds the address in two ways, both from what the manifest already holds: the address follows from the month (as HDFC's and Canara Robeco's do), or the AMC's portfolio page links to it. So it leaves alone the fortnightly files, factsheets and debt schemes a page also lists. It keeps a download only when it is a whole spreadsheet or zip whose bytes match no stored file, names it by its own name, and overwrites nothing. An AMC is reported reached only when every one of last month's files has a successor, and a rerun fetches only what is still missing.

Two limits follow from that rule. A scheme launched this month has no file to succeed, so it shows as Missing on the Coverage tab until its file is saved by hand. And an AMC that renames its file needs a visit that month.

Tested by fetching October 2026 into an empty store that knew only September: 20 of the 41 AMCs were reached, and every October file the store holds for those 20 came back byte for byte, with no other file fetched. `--check` repeats the address part of that test without downloading. The other 21 need one visit a month. Some renamed a file between the two months (Abakkus, AlphaGrep, Franklin Templeton, UTI) or added or dropped one (Aditya Birla Sun Life, Bandhan, NJ). The rest list files through a form, a script or a browser: Axis, Bank of India, Invesco, ITI, Jio BlackRock, JM Financial, Mahindra Manulife, Mirae, Quant, Quantum, SBI, Sundaram, The Wealth Company and Trust. Each `manifest.json` says how October's file was reached. In October that meant decoding the file list with the site's own script for Mahindra Manulife and JM Financial, and pressing the page's download button in a headless browser for Axis and ITI.

Some AMC sites refuse a server's address even in a real browser. On 21 Nov 2026 these were Kotak, Edelweiss, Bajaj Finserv, WhiteOak, Groww, Navi and LIC. Their files have to be saved from a home connection into the same `raw/<amc_slug>/<month>/` folders. The spike does not work around a site's block.

## How it works

| File | What it does |
|---|---|
| `fetch_month.py` | Fetches a new month's files into the store over plain HTTP, records and verifies the store, and lists the AMCs that need a visit. |
| `scheme_master.py` | Reads AMFI's NAV file into one row per scheme with its category tab. |
| `sheets.py` | Reads xlsx, xls, xlsb, csv and HTML-table files as plain rows, one sheet at a time. |
| `portfolio.py` | Finds each portfolio statement on a sheet by its ISIN header row and keeps the equity rows. |
| `matching.py` | Matches the scheme named above a statement to AMFI's scheme list for that AMC. |
| `parse_portfolios.py` | Runs the three above over every file for a month and writes `parsed/<month>/holdings.csv` and `sheets.csv`. |
| `consensus.py` | Classifies each holding as Added, Increased, Reduced, Removed or Held against the previous month. |
| `fundamentals.py` | Exports the app's within-sector company scores by ISIN, with each missing metric and the app's reason. It only reads the database. |
| `selection.py` | Scores the base list on ownership and fundamentals, and gives the draft 20 only when every stock in the running has all its metrics. |
| `build_workbook.py` | Writes the workbook. |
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

On 21 Nov 2026 the draft is withheld. All 93 stocks in the running lack a metric, and 59 of them lack only the promoter holding change, which no company has until the December 2026 shareholding pattern is stored in January 2027. 32 lack EPS growth, 20 of them because their share count rises in a way no stored bonus or split explains (an older bonus or split, or a merger). An NSE corporate actions file uploaded to the app states the older bonuses and splits.

The rule counts Tier A metrics only. It does not count valuation or the Tier B sector KPIs (net interest margin and NPAs for banks, for example), which the app has no value for yet. The tab lists them beside each stock.

Decided on 23 Nov 2026: the promoter holding change stays required, so the first draft is January 2027 at the earliest. Valuation must also be on file for each name a draft lists (its P/E against its own history or a reverse DCF), shown beside the pick and never used to drop one. `selection.py` does not check valuation yet: add it to the export and the rule before the first draft is given. The Tier B KPIs stay outside the rule and are listed as not checked.

## Known limits

- A scheme whose file could not be downloaded or matched is absent. The Coverage tab lists every scheme in AMFI's list with its status.
- Industry labels come from the AMCs and differ slightly between them. The workbook shows the label most schemes use for the stock.
- Disclosures are month-end snapshots. Trades inside the month do not show.
- Fundamentals cover the Nifty 500 only. A base-list stock outside it shows "Waiting for data: no fundamentals on file", and it withholds the draft like any other.
