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

The workbook lands in `.data/mf-consensus/out/mf-consensus-2026-11.xlsx`. Parsing caches each AMC's result, so a rerun only reads files that changed. `check_workbook.py` exits 1 when a hard check fails.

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

**The store** is `.data/mf-consensus/raw/<amc_slug>/<month>/`, with `raw/<amc_slug>/manifest.json` recording each file's address, size and SHA-256 and the AMC's portfolio page. Parsing, building and checking read only the store. `fetch_month.py --verify` confirms every stored file still matches its manifest.

**A new month** is fetched once by `fetch_month.py`, with plain HTTP and no browser. It finds a file in two ways, both from what the manifest already holds: the address follows from the month (as HDFC's and Canara Robeco's do), or the AMC's portfolio page links to it and the link states the month. It skips a link that does not state the month, and a download whose bytes match a stored file, so last month's file cannot land in this month's folder. It takes every file the page names for the month, including debt schemes and factsheets, and the parser leaves those out. `check_workbook.py` also fails when a scheme repeats the previous month to the rupee.

Run against October 2026 with only September known, these two ways reached every file of 27 of the 41 AMCs (`--check`). The other 14 need one visit a month, because their pages list files through a form, a script or a browser: Axis, Bank of India, Invesco, ITI, Jio BlackRock, JM Financial, Mahindra Manulife, Mirae, Quant, Quantum, SBI, Sundaram, The Wealth Company and Trust. Each `manifest.json` says how October's file was reached. In October that meant decoding the file list with the site's own script for Mahindra Manulife and JM Financial, and pressing the page's download button in a headless browser for Axis and ITI.

Some AMC sites refuse a server's address even in a real browser. On 21 Nov 2026 these were Kotak, Edelweiss, Bajaj Finserv, WhiteOak, Groww, Navi and LIC. Their files have to be saved from a home connection into the same `raw/<amc_slug>/<month>/` folders. The spike does not work around a site's block.

## How it works

| File | What it does |
|---|---|
| `fetch_month.py` | Fetches a new month's files into the store over plain HTTP, verifies the store, and lists the AMCs that need a visit. |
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

On 21 Nov 2026 the draft is withheld. All 93 stocks in the running lack a metric, and 59 of them lack only the promoter holding change, which no company has until the December 2026 shareholding pattern is stored in January 2027. 32 lack EPS growth, 18 of them because a bonus, split or merger older than Upstox's 12-month feed is not on file. An NSE corporate actions file uploaded to the app states the older bonuses and splits.

The rule counts Tier A metrics only. It does not count valuation or the Tier B sector KPIs (net interest margin and NPAs for banks, for example), which the app has no value for yet. The tab lists them beside each stock.

## Known limits

- A scheme whose file could not be downloaded or matched is absent. The Coverage tab lists every scheme in AMFI's list with its status.
- Industry labels come from the AMCs and differ slightly between them. The workbook shows the label most schemes use for the stock.
- Disclosures are month-end snapshots. Trades inside the month do not show.
- Fundamentals cover the Nifty 500 only. A base-list stock outside it shows "Waiting for data: no fundamentals on file", and it withholds the draft like any other.
