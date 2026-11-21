# Mutual fund consensus workbook

Builds an Excel workbook of what every actively managed equity mutual fund scheme in India holds, one tab per SEBI category, with a month-on-month change matrix and a ranked list of the most widely held stocks. The ranked list is the starting universe for picking a 20-stock portfolio. It runs beside the top-down research funnel as a second, bottom-up method.

This is a spike. It runs from the command line, reads files from `.data/mf-consensus/` and writes a workbook there. Nothing in the app imports it, and it places no orders.

## Monthly run

AMCs publish each month's portfolios by about the 10th of the next month. For a new month, say November 2026:

1. Download each AMC's monthly portfolio file into `.data/mf-consensus/raw/<amc_slug>/2026-11/`. `amcs.json` in the data folder lists every AMC, its slug and AMFI's link to its disclosure page. `raw/<amc_slug>/manifest.json` records the exact URL each October file came from.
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

## Sources

Only two sources feed the holdings:

- Each AMC's own monthly portfolio disclosure, the statement SEBI requires it to publish. AMFI's portfolio disclosure page links to every AMC's copy.
- AMFI's `NAVAll.txt`, which names every scheme and its SEBI category.

No aggregator site is read, and no fetcher runs on a schedule. The spike itself downloads nothing. It reads whatever is in `raw/`.

For the October 2026 run an assistant session downloaded the files, once, from each AMC's own site. Most came from the page's links or the document list the page itself calls. Each `manifest.json` says how. Four cases went further than a plain download, and Kushagra should decide whether to keep doing them:

- Mahindra Manulife and JM Financial return their file lists encrypted, and the session decoded them with the key in the site's own script. JM's page shows the same files as ordinary links in a browser. Mahindra Manulife's list was not confirmed that way.
- HDFC's page refuses a server, so the session requested files from HDFC's public file host by their published name pattern.
- Axis and ITI were read by opening the page in a headless browser and pressing its download buttons.

Some AMC sites refuse a server's address even in a real browser. In November 2026 these were Kotak, Edelweiss, Bajaj Finserv, WhiteOak, Groww, Navi and LIC. Their files have to be saved from a home connection into the same `raw/<amc_slug>/<month>/` folders.

## How it works

| File | What it does |
|---|---|
| `scheme_master.py` | Reads AMFI's NAV file into one row per scheme with its category tab. |
| `sheets.py` | Reads xlsx, xls, xlsb, csv and HTML-table files as plain rows, one sheet at a time. |
| `portfolio.py` | Finds each portfolio statement on a sheet by its ISIN header row and keeps the equity rows. |
| `matching.py` | Matches the scheme named above a statement to AMFI's scheme list for that AMC. |
| `parse_portfolios.py` | Runs the three above over every file for a month and writes `parsed/<month>/holdings.csv` and `sheets.csv`. |
| `consensus.py` | Classifies each holding as Added, Increased, Reduced, Removed or Held against the previous month. |
| `fundamentals.py` | Exports the app's within-sector company scores by ISIN. It only reads the database. |
| `selection.py` | Scores the base list on ownership and fundamentals and picks the draft 20. |
| `build_workbook.py` | Writes the workbook. |
| `check_workbook.py` | Checks coverage and the arithmetic, and reads the finished workbook back. |
| `overrides.csv` | Names the scheme for a sheet the matcher cannot place. `-` skips a sheet. |
| `test_mf_consensus.py` | Tests for parsing, matching, change classification and selection. Run `uv run --with pytest pytest test_mf_consensus.py`. |

A row counts as equity when its ISIN is an Indian equity share (`INE` or `IN9`, security type `01`) or a foreign share listed under an equity heading. Debt, money market, derivatives, REITs, InvITs and mutual fund units are left out.

A scheme belongs to a tab when AMFI lists it under that equity category. Index funds, ETFs, hybrid funds and funds of funds have no tab.

## Reading the change matrix

Changes compare share counts, so a price move alone does not show as a change. A scheme that held 1,000 shares and now holds 1,200 shows Increased. A change under 1% of the shares shows Held. When most holders of a stock show the same share multiple, the builder treats it as a split or bonus and adjusts for it. When a company's ISIN changes between months, the builder treats the old and new ISIN as one stock.

## The draft 20

The base list is every stock in the top 25 of at least one diversified category by total weightage. The Shortlist tab scores each on two things, 0 to 100 within the list:

- Ownership: how many schemes hold it, how large the average position is, and the share of holders who bought more this month.
- Fundamentals: the app's Tier A company score (`alphapulse.companies`), a Z against the stock's own sector.

The draft takes stocks held by at least 10% of schemes that sit at or above their sector's median on fundamentals with at least four metrics, ranks them by the average of the two scores, allows six names per NSE industry group, and weights them equally. The rule is in `selection.py`.

The draft has no valuation check, because the fundamentals data has no price history. It is a first cut to argue with.

## Known limits

- A scheme whose file could not be downloaded or matched is absent. The Coverage tab lists every scheme in AMFI's list with its status.
- Industry labels come from the AMCs and differ slightly between them. The workbook shows the label most schemes use for the stock.
- Disclosures are month-end snapshots. Trades inside the month do not show.
- Fundamentals cover the Nifty 500 only. A base-list stock outside it shows "Not scored".
