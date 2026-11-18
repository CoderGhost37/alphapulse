# AlphaPulse progress

_Last updated 18 Nov 2026, with the AMFI market-cap list slice._

Read this first in a new thread. Then read `CLAUDE.md` (rules and commands), `docs/plan-fable.md` (the dashboard plan) and `docs/plan-research-funnel.md` (the top-down research funnel, built first). Update this file in the PR that changes what it says.

## Where and how work happens

- **All build work runs on the VPS, not the Mac.** `ssh kushagra-vps` (Tailscale must be up on the Mac). The checkout is `~/code/alphapulse`.
- **Stay inside `~/code/alphapulse` on the VPS.** Worktrees go in `.claude/worktrees/` and scratch files in `.data/`; both are gitignored. No global installs, no `/tmp` files, no tmux sessions. Ask before installing anything outside the project.
- `uv` is at `~/.local/bin/uv`; put it on `PATH` first. `bun`, `gh` and `git` are installed system-wide. There is no Docker on the VPS.
- `gh` on the VPS is logged in as CoderGhost37 with the `workflow` scope.
- **PRs can be merged without asking** (Kushagra's standing permission). Merge only when CI is green. One branch and one PR per item, with small ordered commits that each pass the checks (see `CLAUDE.md`).
- Branch from `origin/main` in a new worktree, run the checks there, push, open the PR, wait for CI, merge with a merge commit, then delete the branch and the worktree.

## Built and merged

| PR | What |
|---|---|
| #1 | AMFI NAV file format spike (`docs/spikes/amfi/`) |
| #2 | Repo scaffold, redacting logger, Compose stack (main plan item 5) |
| #3 | Core schema: reference, ledger, prices, ops (item 6) |
| #4 | Frontend shell, shared components, live API and database health on the System screen (item 8, partly) |
| #5 | Indicator maths (EMA, SMA, Wilder RSI, MACD, ATR) and XIRR with golden tests (item 19) |
| #6 | Job runner, `job_run` ledger, IST market calendar (item 7) |
| #7 | FIFO lot engine, holding-period maths, lot rebuild (part of items 10 and 14) |
| #8 | Research funnel plan |
| #9 | CI: ruff, mypy, pytest on Postgres, frontend checks, gitleaks, Compose boot |
| #10 | AMFI NAV ingest four times a night, with checks and a resumable history backfill (item 9) |
| #11 | Research funnel source spike (`docs/spikes/research-sources/findings.md`) |
| #12 | Macro series ingest: World Bank (weekly), IMF WEO (weekly), MOSPI monthly IIP (daily). Every revision kept by `known_from`. Funnel phase R2 |
| #13 | Kushagra's funnel decisions recorded in `docs/plan-research-funnel.md` |
| #14 | Macro API: series list, and observations as known at any moment (`as_of`) |
| #15 | Market screen: macro series table, filters, and a detail card with revisions, raw responses and "As known on" |
| #16 | Nifty 500 universe: `alphapulse universe import --as-of DATE FILE`, dated membership, 24 sectors, and Financial Services split by name rules into banks, NBFCs, insurance and capital markets. API to list members and set a sector by hand. Funnel phase R1, partly |
| #17 | FRED job (daily 07:00 IST): monthly averages of DGS10, DFF, DTWEXBGS, DCOILBRENTEU and DEXINUS, using the key in `FRED_API_KEY_FILE` |
| #18 | Line chart for a macro series on the Market screen |
| #20 | Sectors screen: the Nifty 500 by sector with each placement's basis, reason and NSE industry, review counts and filters. Confirm a placement (`POST /api/universe/instruments/{isin}/sector/confirm`, refused with 409 if the sector changed since it was shown) or move it, both kept by later imports. Upload a dated constituent CSV from the screen (`POST /api/universe/imports`, raw `text/csv`, at most 1 MiB). Imports of one index wait for each other. The API mounts raw data read-write to store uploaded files. Funnel phase R1, partly |
| #21 | MOSPI CPI job (daily 19:15 IST): All India combined CPI general index and year-on-year inflation, 2024 base, `Current` series only. The first run reads every year, later runs this year and last. Each MOSPI dataset now decides its first-run backfill from its own series codes, so CPI data cannot stop the IIP backfill or the other way round. Funnel phase R2 |
| #22 | MOSPI WPI job (daily 19:30 IST): the all-commodities Wholesale Price Index on the 2022-23 base, compiled by the Office of the Economic Adviser and served by MOSPI's eSankhyiki API. Index only, no inflation derived, no older base spliced on. The first run reads every year of the base (Apr 2023 on), later runs this year and last. Its first-run check reads only `wpi:2022-23:` codes. CPI and WPI share one set of page checks. Funnel phase R2 |
| #23 | MOSPI quarterly real GVA job (daily 19:45 IST): GVA at 2022-23 prices for the eight broad sectors and the total, nine series from Q1 2022-23 (153 points on 18 Nov 2026). Every run reads every quarter of the base, one request per industry, because a release can revise any quarter. Migration `0011` adds the `quarterly` frequency and `macro_series.year_start_month` (1 to 12, default 1); India's series use 4. The API sends `year_start_month`, and the Market screen names a January 2026 quarter `Q4 FY 2025-26` while calendar series keep `2025` and `Sep 2026`. A backend test now fails when the committed `openapi.json` is stale, and the schema parity test compares column lengths. No nominal GVA, annual estimates or growth rates. Funnel phase R2. On mobile, the selected chart value sits below the plot so the full label stays visible. |
| #24 | World Bank Pink Sheet job (daily 08:00 IST): monthly averages in nominal US dollars of Dubai crude, Australian coal, Japan LNG, aluminium, copper, gold, silver, urea and DAP from Jan 2000, nine `world_bank` series coded `pink:<slug>` (2,898 points on 18 Nov 2026). The job takes the one `CMO-Historical-Data-Monthly.xlsx` link from the commodity markets page and reads the whole workbook every run with the standard library, so the first run is the backfill. Migration `0012` adds `macro_publication` (the date a stored file says it was published) and `macro_series_edition` (that file's definition and credit for a series, from the run that captured it). The observations API sends an `edition` block chosen by capture time at `as_of`, null for every other source, and the Market detail card shows the publisher's date, the capture time, the definition and the credit. The raw route sends a World Bank XLSX as its exact bytes, as a download; every other file stays redacted text. No iron ore, real prices, forecasts, growth or scoring. Funnel phase R2 |
| this PR | AMFI market-cap list, loaded by hand: `alphapulse universe caps FILE` or the AMFI card on the Sectors screen (`POST /api/universe/cap-lists`, the XLSX as the raw body, at most 4 MiB). The file loads whole or not at all, and its period comes from its title. Migration `0013` adds `cap_list` (one per file content), `cap_list_entry` (every ISIN AMFI ranks, REIT units included, with rank, SEBI category and column J exactly as published, as `db.Crore`, `Numeric(38, 24)`) and `cap_list_capture` (each upload, its raw file and capture time). The list in use at a moment is the latest period among those captured by then, then its latest capture, so an older period stays history and a corrected file for the current period takes over. A file already the latest for its period writes nothing. Members join by exact ISIN when read, in either upload order, and nothing is written to instruments, membership, sectors or the audit log. `GET /api/universe` adds `cap_list` and each member's `cap` (listed, not in the list, or not loaded); `GET /api/universe/caps?isin=&as_of=` reads up to 500 ISINs at a moment; `GET /api/universe/cap-lists` lists captures. The Sectors screen shows a Market cap (AMFI) column and filter, and the card shows the list in use and the latest captures. `alphapulse/ooxml.py` is now the shared bounded workbook reader (it reports a formula's saved result and never evaluates it); the Pink Sheet uses it unchanged. The raw route sends an AMFI XLSX as its exact bytes. No automatic download, no NSDL. Funnel phase R1, partly |

Scheduled jobs: `heartbeat`, `stale_run_sweep`, `amfi_nav`, `macro_world_bank`, `macro_imf`, `macro_mospi_iip`, `macro_mospi_cpi`, `macro_mospi_wpi`, `macro_mospi_gva`, `macro_fred`, `macro_pink_sheet`. Migrations run to `0013`. Live screens: Market, Sectors and System; every other screen is still a planned placeholder.

## Decisions already made

These are all in `docs/plan-fable.md` and `docs/plan-research-funnel.md`. The ones that steer the next work:

- **The research funnel is built before the rest of the dashboard.** Upstox pieces are built when a funnel step needs them.
- **Extraction of report text uses a paid AI API** with a monthly spending cap shown in Settings and on the System screen. The R0 trial on four documents sets the cap.
- **The first detailed sector metric sets:** banks, NBFCs, IT, pharma, capital goods, cement, autos and FMCG.
- **Small caps** pass the screen only with ₹25 crore daily liquidity, and only in top-ranked or "early" sectors.
- **Defaults Kushagra has seen and not changed:** real long-term book with a 1–3 year horizon; Z-scores both rank sectors and set weights (top about 6 sectors, `w ∝ exp(0.5·z)`, 30% sector cap); 8% stock cap; Nifty 500 benchmark; sectors scored monthly, companies quarterly.
- **No scraping.** The Nifty 500 file is uploaded by hand, from the Sectors screen or the CLI, until niftyindices.com's terms of use are checked.

## Secrets

- **FRED API key:** on the VPS at `~/code/alphapulse/.data/secrets/fred_api_key` (mode 600). For a local run, set `FRED_API_KEY_FILE` to that path. The VPS Compose overlay expects it at `/etc/alphapulse/fred_api_key`; Kushagra copies it there himself if Docker is ever used on the VPS.
- **Not yet supplied:** the Upstox Analytics Token, and the Groww TOTP.
- Ask for a secret with the `request_secret` tool, never in chat.

## Remaining work, in order

### Next: research funnel

1. **More macro sources** (funnel R2):
   - **RBI:** sectoral deployment of bank credit, repo rate history and the USD/INR reference rate are **pending access, or a manual file upload**. The routes exist; none is automated. Source research is in `.data/source-discovery/rbi/report.md` on the VPS (18 Nov 2026), with a coordinator correction at the bottom.
     - USD/INR: RBI's reference-rate archive (`rbi.org.in/Scripts/ReferenceRateArchive.aspx`, its "Download to: Excel" form) returns an HTML table named `.xls`, daily from 25 Aug 1998, with a gap from 10 Jul 2018 to 11 Apr 2022 (FBIL took over the rate on 10 Jul 2018). Automation waits until the caching and deep-linking clauses in RBI's disclaimer are clarified for this use.
     - Sectoral credit and the repo rate history: the release and policy pages on `rbi.org.in` load, but every file on `rbidocs.rbi.org.in` (the `SIBC*.xlsx` statements, Handbook Table 40) returns an HTML bot challenge to the VPS instead of the file. The path is a file Kushagra downloads in a browser and uploads.
     - DBIE (`data.rbi.org.in`) has no documented public API.
     - Do not automate RBI until this is settled.
   - **More MOSPI national accounts.** Quarterly real GVA by broad sector is built. Not built: annual GVA, which has 15 industries and 18 sub-industries but needs an estimate-stage column (Provisional, First Revised, Final) and a rule for advance estimates of an unfinished year; nominal GVA, which is in the same rows (a product call for Kushagra); and any older-base back series. Source research is in `.data/source-discovery/nas/report.md` on the VPS (18 Nov 2026). More CPI slices (rural, urban, divisions) and WPI major groups are a catalogue change on their routes if a sector factor needs them.
   - **More Pink Sheet series** are one catalogue line each in `macro/catalogue.py` once the unit and definition are checked: Europe gas (TTF), zinc, rubber TSR20 (from 1999), palm oil (replaced from Jan 2026) and crude average. Brent is left out because FRED's `DCOILBRENTEU` already has it. Iron ore waits until its unit is settled. Source research is in `.data/source-discovery/pink-sheet/report.md` on the VPS (18 Nov 2026).
   - **WDI release dates.** The WDI API's `lastupdated` could fill `macro_publication` for the WDI job. Not built.
   - **NSDL FPI by sector,** fortnightly. Check its terms first; otherwise upload by hand.
2. **R0 leftovers:**
   - Terms of use for niftyindices.com and NSDL.
   - **AMFI market-cap list:** found and built as a manual upload (see the table). Automating the twice-yearly download is technically open but deferred until Kushagra reads AMFI's terms (see Gotchas). Source research is in `.data/source-discovery/amfi-marketcap/report.md` on the VPS (18 Nov 2026). AMFI's monthly list for new listings and demergers (SEBI Master Circular clause 3.9.4) was not found and is not built.
   - PDF parsing quality on RBI, IMF, Budget and broker documents.
   - The extraction trial: quote-check pass rate and cost per document.
3. **R3: documents and extraction.** Source library, page store, extractor port with a quote check against the page text, review queue.
4. **R4: themes.** Theme lifecycle, theme-to-sector exposure matrix, macro tailwind factor.
5. **R5: sector scoring.** Seven factors, robust Z-scores (median and MAD, clipped at ±3), composite, stage (not started, starting, just started, underway, fading), weights, Sectors screen. Factors 1 and 2 (themes and activity data) need no Upstox. Factors 3 to 7 need Upstox prices and fundamentals, and FPI flows.
6. **R6 to R8:** sector metric YAML sets, quality gates, the universe screen, deep research, candidates, portfolio proposal, backtest.

Chart follow-ups from PR #23 verification: axis text remains small at 320px, touch selection does not persist, and the mobile readout changes the table position when selected.

### Needs Kushagra

- **Upstox Analytics Token,** for main plan Phase 0 item 1 and everything that needs prices or fundamentals.
- **Groww login test** (Phase 0 item 2) and a real CAS and Groww trade export (item 4).

### Main dashboard, after the funnel or when the funnel needs it

- Phase 0 items 1, 2 and 4.
- Phase 1 items 8 (login, and the rest of the System screen: jobs, raw data viewer), 10 (CAS import) and 11 (fund holdings, Today, XIRR drawer).
- Phases 2 to 6 as listed in `docs/plan-fable.md`.

### Left over from an earlier session

`~/code/alphapulse/.claude/worktrees/agent-aca74a160f3c8d21d` (branch `rules`) holds an **uncommitted rules engine**: `backend/src/alphapulse/rules/`, about 2,250 lines, for main plan item 20. It has not been reviewed or tested. Do not delete it. Decide with Kushagra whether to finish it or start item 20 fresh. The other two `agent-*` worktrees are clean and their branches are merged.

## Gotchas learned the hard way

- **Adding a `Source` value** needs a hand-written migration that drops and recreates the `source` CHECK on every table that has one: `transaction`, `corporate_action`, `cash_flow`, `holding_snapshot`, `market_day`, `market_calendar_year`, `raw_artifact` and `macro_series`. Copy `migrations/versions/0010_add_fred_source.py`.
- **A new migration moves head.** `tests/test_db.py`'s 0011 and 0012 tests check the revision after a refused downgrade, which is head, so they say `0013` now. The `0013` downgrade refuses while any market-cap list, entry or capture is held.
- **Source file editions.** A file's own publication date goes in `macro_publication`, once per raw artifact. A series' definition and credit from that file go in `macro_series_edition`, added by `record_edition` only when the series' latest edition came from another file. Read editions by `macro_series_edition.known_from`, never `raw_artifact.fetched_at`: the raw store keeps the first fetch time of identical bytes, so a file that returns after another one has an old `fetched_at`. A run that changes only a file's notes adds editions and returns 0, because macro jobs count observation rows. The `0012` downgrade refuses while either table has rows.
- **The raw route sends exact bytes** only for the `(source, media type)` pairs in `_DOWNLOADS` in `system_api.py`, now the World Bank's XLSX and AMFI's XLSX. Everything else is decoded and redacted, a broker's workbook and AMFI's NAV text included. Never add a pair for a source that can hold secrets.
- **AMFI market-cap captures.** Read the list in use from `cap_list_capture.captured_at`, never `raw_artifact.fetched_at`, which keeps the first fetch of identical bytes. `import_cap_file` takes its own advisory lock, not the index import's, and reads the clock once inside it, so the later of two imports gets the later capture time as long as the wall clock does not run backwards. HTTP passes the app clock, never the request's `Now`. A capture's raw artifact must hold the list's own bytes (same sha256); the importer refuses otherwise.
- **Workbooks:** read XLSX only through `alphapulse/ooxml.py`. A cell is a `Number` (its stored text, with `.value` None when that text is not a decimal literal), `Text`, `Formula` (with its saved result, never evaluated) or `Unsupported`. Each source decides what it accepts: the Pink Sheet refuses formulas and rounds to 15 digits; AMFI accepts saved numbers only in A and J and keeps them exactly. Only the document, sheet and shared-string parts are opened.
- **Adding a `MacroFrequency` value** needs a hand-written migration that swaps the `frequency` CHECK and widens the column if the new value is longer, as `0011` does for `quarterly` (`VARCHAR(7)` to `VARCHAR(9)`). Its downgrade refuses while a row uses the new value. `tests/test_db.py` now compares column lengths, so a missed widen fails it.
- **Every `Numeric` column needs an explicit precision and scale.** `tests/test_schema.py` enforces it.
- **SQLAlchemy 2.1:** `.distinct(col)` and `Result.tuples()` raise deprecation warnings, and tests turn warnings into errors. Use `.all()`, and avoid `DISTINCT ON`.
- **Tests:** a test that uses both the rolled-back `session` fixture and `clean_ops` can deadlock, because TRUNCATE waits on the open transaction. Give such a module its own `session` fixture on `clean_ops`, as `tests/test_universe_import.py` does.
- **Catch-up runs:** a worker started in tests must set `JOB_CATCH_UP=false`, or it runs real catch-up jobs against the network.
- **gitleaks scans every commit.** Fake keys in tests must look fake and low-entropy, such as `fred-test-key`. A flagged commit has to be rewritten, not just fixed in a later commit.
- **Log redaction:** text after an identifier containing "secret", "token", "password" or "api_key" plus a colon is redacted. Don't put those words in exception class names.
- **Source quirks:**
  - The IMF CDN refuses a User-Agent unless it names a known client, so the app sends `AlphaPulse/0.1 python-httpx`.
  - The World Bank API stalls on multi-country queries, so the app asks for one country per request.
  - MOSPI: `limit` can be at most 200. An empty year returns `{"data": [], "msg": "No Data Found"}` with no `meta_data`.
  - MOSPI CPI (`/api/cpi/getCPIData`, contract at `esankhyiki.mospi.gov.in/layout/swagger_user_cpi.yaml`): `limit` is at most 100, and the 2024 base always returns `meta_data`. Filter codes are not validated, so a wrong code returns no data rather than an error. The 2024 base has a `Current` series from Jan 2025 and a `Back` series for 2013 to 2024, which is the 2012-base index rescaled (Dec 2024 inflation 5.22 in both). AlphaPulse keeps only `Current`, so it never splices the two baskets. Inflation on the 2024 base starts in Jan 2026; the 2025 rows have none.
  - MOSPI WPI (`/api/wpi/getWpiRecords`, current contract at `esankhyiki.mospi.gov.in/layout/swagger_user_wpi.yaml`; the older copy in the `nso-india/esankhyiki-mcp` GitHub repo differs, so do not rely on it): guest access, no token, rate-limited per IP; `limit` is 1 to 200. `base_year` defaults to 2011-12, so the job always sends it. WPI is compiled by the Office of the Economic Adviser and MOSPI serves it. On the 2022-23 base, `major_group_code=1000000000` is the all-commodities headline, one row a month from Apr 2023 (43 rows to Oct 2026), with `group`, `sub_group`, `sub_sub_group` and `item` null. Values are strings such as `"113.3"`. The 2011-12 base names its columns `majorgroup`, `subgroup` and `sub_subgroup`. Filter codes are not validated, so a wrong or dropped code answers `200` with `"No Data Found"` and no `meta_data`; the job treats that as an error.
  - MOSPI NAS (`/api/nas/getNASData`, current contract at `esankhyiki.mospi.gov.in/layout/swagger_user_nas.yaml`): guest access, `limit` 1 to 200. `indicator_code=1` is national GVA. On the 2022-23 base, `frequency_code=Quarterly` has nine industry codes: 1, 2, 3, 4, 5, 6, 9 and 12 are the broad sectors and 15 is the total. Rows carry the industry name, never the code, so the job checks each row's name against the code it asked for. `year` is a financial year such as `2025-26`, from 1 April, so Q4 2025-26 is January to March 2026 and is stored on 1 Jan 2026. Values are integer crore strings, rounded by MOSPI; they matched all 27 Q1 cells of the 31 Aug 2026 press note. Quarterly rows have a null `revision`, yet each release can revise every earlier quarter, and no row, header or route gives a release date or vintage. An unknown query parameter is dropped silently, and a wrong code answers `200` with "No Data Found". The responses carry no `requestId`, though the contract shows one. The server's `Date` header ran about 11 s ahead of the VPS clock.
  - The GVA job checks that all nine industries answer the same quarters before it writes. That catches a release that adds a quarter between two of its requests, but not one that only revises quarters between them. The next run stores those values.
  - FRED gives monthly averages for finished months only.
  - World Bank Pink Sheet (`macro/pink_sheet.py`): the workbook's folder id changes with each release, and the page links the annual workbook and the PDFs beside it, so the job takes the one https link on `thedocs.worldbank.org` ending `/CMO-Historical-Data-Monthly.xlsx` and follows no redirect. Both hosts send gzip through Cloudflare with no `Content-Length` (cache `HIT`, `age` about 6 days), so the caps (2 MiB page, 8 MiB workbook) count bytes as they stream. `Monthly Prices` has the title in A1 to A4 (A4 is `Updated on November 03, 2026`, a date with no time), names in row 5, units in row 6 and one month a row from row 7 as `2026M10`. Some names end in spaces or an editorial ` **`; units must match exactly. Missing months are `…` or `...`, and the notes say `..`; none is stored. Four `#VALUE!` cells sit in an unread rice column. Cells hold the double behind each value, such as `135.19999999999999`, so the reader keeps 15 significant digits with `Decimal`, which matched all 27 Aug to Oct 2026 cells of the November PDF. Definitions are in `Description` column B and providers in its `Sources` column; LNG's says its last two months are estimates. The release date is the second business day of the month (next 2 Dec 2026). `customXml/item1.xml` is UTF-16 and never read.
  - Pink Sheet terms: the World Bank data catalogue entry 0038238 lists the dataset as Public under CC BY 4.0, and the dataset terms ask for the credit "The World Bank: Dataset name: Data source". The workbook's sensitivity label and the PDF's page footers say `Official Use Only`. The raw file keeps that label. No legal conclusion is drawn about it or about the third-party providers.
  - The Nifty 500 file can contain placeholder rows such as `Dummy HEG Ltd.` with ISIN `DUM545A01024`. They are skipped and counted.
  - AMFI market-cap list (`universe/amfi_caps.py`): the page is `amfiindia.com/otherdata/categorisation-of-stocks`, whose embedded JSON gives each half year's PDF and Excel links. The files sit on three paths with uneven names, two links end in a space, so links must come from the page, never be built. The Excel file is the machine-readable one; the PDF is a print of it. Each XLSX has one sheet (`FINAL` in Jun 2026, `Sheet1` in Dec 2025), the title in A1 (`... during the six months ended 30 June 2026`), eleven headers in row 2 and one company a row from row 3, ranked by column J. Jun 2026 stores A3:A252 (`RANK`) and every J (`AVERAGE`) as shared formulas with saved results; Dec 2025 has no formulas. J is in INR crore with up to 20 decimal places and E notation (`4.9799999999999996E-4`). Dec 2025 has ten tail rows with BSE `0` beside J `0.000498`, so J is taken as published, never recomputed. Counts: 5,427 rows (100/150/5,177) for Jun 2026 and 5,372 (100/150/5,122) for Dec 2025; Jun 2026 ranks six REIT units (ISIN characters 8 and 9 are `25`). Jash Engineering and Shekhawati Industries have two ISINs each, each ranked. Against the Nifty 500 fixture, Jun 2026 matches 499 members (100 large, 147 mid, 252 small); TD Power is `INE419M01035` in the Nifty file but `INE419M01027` at AMFI, so it shows as not in the list. Dec 2025 matches 485 and leaves 15 out. The bands are SEBI's Master Circular for Mutual Funds (20 Mar 2026), clause 3.9.1. 5,427 rows pass the reader's check of at least 251, which is a shape check, not proof the list is complete.
  - AMFI files carry staff names, an internal host and a `Classification` label in `docProps` and `customXml`, and a folder path in `xl/workbook.xml`. The reader never opens the first two and reads only sheet names from the third. The raw store keeps the file unchanged and its download link says "Download as uploaded (unchanged file)"; nothing claims those fields were removed. No API response or log carries them.
  - AMFI terms (captured 18 Nov 2026): a personal, non-commercial right to use the site, and "You shall not store electronically any significant portion of any part of the Site." The import Kushagra runs by hand keeps the uploaded file in the raw store, and the tests commit 41 of AMFI's rows. Doing this by hand does not settle how that clause applies. Automated download waits until Kushagra has read it.
- **Scrollable tables:** the scroll container is positioned so absolute screen-reader labels stay inside it. Without that containing block, hidden labels in wide tables can enlarge the mobile page even when the visible cells are clipped. Upload messages wrap long filenames too. Chrome checks cover both tables at 320 and 390 pixels.
- **Frontend file inputs in tests:** jsdom ignores files set by `userEvent.upload` when it checks `required` and builds `FormData`, so a file input reads its file through `onChange` into state.
- **Shell quoting over SSH:** write a script into `.data/` with a quoted heredoc, then run it. Inline nested quotes break.
