# Research funnel source spike (Phase R0, items 2 and 3)

Date: 17 Nov 2026 IST. Fetched from the VPS between 15:20 and 16:00 IST. About 40 requests, spaced out, most of them single small files.

Labels: **observed** means seen in a response fetched today. **assumed** means not verified.

The probe script and small fixtures live in `spikes/research-sources/`. Run `python3 spikes/research-sources/probe.py --help`.

## Summary

| Source | Plan's use | Result | Access |
|---|---|---|---|
| World Bank WDI | Global growth and trade (L1) | **Works** | REST API, JSON, no key |
| World Bank Pink Sheet | Monthly commodity prices (L1) | **Works** | One XLSX, monthly |
| IMF DataMapper | WEO projections (L1) | **Works, with a caveat** | REST API, JSON, no key. The CDN refuses a browser-like User-Agent from the VPS. |
| IMF SDMX 3.0 | WEO and other dataflows (L1) | **Reachable** | `api.imf.org`, SDMX JSON |
| FRED | US rates, dollar index, Brent (L1) | **Needs a free API key** | The keyless CSV endpoint timed out from the VPS |
| MOSPI | IIP by industry, CPI (L2) | **Works** | `api.mospi.gov.in`, JSON, paginated, no key |
| RBI press releases | Policy dates, documents (L2) | **Works** | RSS, last 10 items |
| RBI DBIE | Sector credit, repo, forex (L2) | **Not checked yet** | The portal loads; the download or API route is still to find |
| Nifty 500 list | Universe and sector taxonomy (L5) | **Works** | One CSV. `robots.txt` allows the path. Terms of use still to read. |
| AMFI cap categorisation | Large, mid, small buckets (L5) | **Not found** | The old page is gone after AMFI's site rebuild; not in the sitemap |
| NSDL FPI by sector | Foreign flows factor (L3) | **Works** | One HTML table per fortnight, back to 2014 |

## World Bank

### WDI API (observed)

- `GET https://api.worldbank.org/v2/country/IND/indicator/NY.GDP.MKTP.KD.ZG?format=json&mrv=5` returns `200 application/json`.
- The body is a two-element array: paging metadata (with `lastupdated`, `2026-11-11` today), then observations with `date` (year as a string) and `value` (a float, or null).
- Latest India real GDP growth point: 2025, 7.57%.
- Fixture: `spikes/research-sources/fixtures/worldbank-india-gdp.json`.

### Pink Sheet (observed)

- The monthly file is linked from `https://www.worldbank.org/en/research/commodity-markets`. Today's link is `https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx` (588 KB).
- **The URL has a document hash in it.** The ingest job should read the link from the commodity markets page each month, not hard-code it.
- Sheets: `Monthly Prices`, `Monthly Indices`, `Description`, `Index Weights`, `Mismatch Details`.
- `Monthly Prices`: row 5 has commodity names, row 6 units, data from row 7. The period is a string like `1960M01`. Missing values are `…` (U+2026), not blank.
- Latest row: `2026M10`.

## IMF

### DataMapper (observed)

- `GET https://www.imf.org/external/datamapper/api/v1/NGDP_RPCH/IND` returns `200 application/json` with User-Agent `curl/8.5.0`.
- With User-Agent `Mozilla/5.0 (compatible; ...)` the same URL returns `403 Access Denied` from the CDN. The ingest job must send a plain, honest client User-Agent.
- **The country filter is ignored.** The body has every country (122 KB). Filter on our side.
- Shape: `values.NGDP_RPCH.IND` is a map of year to value, including projections. India today: 2025 7.8, 2026 7.0, 2027 7.0, out to 2031.
- Fixture (India only): `spikes/research-sources/fixtures/imf-datamapper-india-gdp.json`.

### SDMX 3.0 (observed)

- `GET https://api.imf.org/external/sdmx/3.0/structure/dataflow/IMF.RES/WEO/+` returns `200 application/vnd.sdmx.structure+json;version=2.0.0`.
- It is the richer route (full WEO database, vintages) but needs SDMX key handling. Use DataMapper first; switch only if a needed series is missing.

## FRED (observed)

- `api.stlouisfed.org/fred/series/observations` returns `400` with "Variable api_key is not set". A free key is needed.
- `fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10` failed twice from the VPS: once an HTTP/2 stream error, once a 40-second timeout with no bytes.
- **Needed from Kushagra:** a free FRED API key, stored like the other secrets.

## MOSPI (observed)

- `https://api.mospi.gov.in/` is a single-page app. The Swagger pages under `/api-docs/<product>` currently serve an internal CMS spec, not the data API. The endpoints below were found by trying names.
- All return `200 application/json` with `{data, meta_data, msg, statusCode}`. `meta_data` has `page`, `totalRecords`, `totalPages`, `recordPerPage`.
- Paging: `?page=N` and `?limit=N`. The default limit is 10 and the maximum is **200**; `limit=500` returns `{"success": false, "message": "Limit cannot be greater than 200"}`.
- Filters that work on `getIIPMonthly`: `year` (calendar year), `base_year` (`2022-23`), `month_code` (1 to 12) and `type` (`Sectoral`, `Use-based category`, `General`). `month=September` is ignored.
- Sizes: all monthly IIP is 17,196 rows. One year on the 2022-23 base is 387 rows (2 pages at limit 200). One month is 43 rows.
- Numbers come as strings (`"index": "158.9"`). Parse them to `Decimal`.

| Endpoint | Content |
|---|---|
| `/api/iip/getIIPAnnual` | Annual IIP by base year (1993-94, 2011-12, 2022-23), type (General, Sectoral, Use-based category), category and sub-category; index and growth rate. 1,405 records. |
| `/api/iip/getIIPMonthly` | Monthly IIP, same breakdown. Latest month today: **September 2026**. |
| `/api/cpi/getCPIIndex` | CPI by base year, state, rural or urban, group and subgroup |

- `getCPIAnnual`, `getWPIAnnual` and `getNASAnnual` do not exist (the SPA's HTML comes back). WPI and national accounts endpoints are still to find.
- Two IIP base years overlap (2011-12 and 2022-23). Keep the base year on every row and never mix them in one series.
- Fixture: `spikes/research-sources/fixtures/mospi-iip-annual.json` (first page).

## RBI

### Press release RSS (observed)

- `https://rbi.org.in/pressreleases_rss.xml` returns `200 text/xml`, 153 KB, with the **latest 10 items** only. Polling it hourly, as the main plan already does, is enough not to miss any.
- Each item has `title`, `link` (`BS_PressReleaseDisplay.aspx?prid=<n>`), `pubDate` (no time zone in the string; IST, assumed) and an HTML `description` with the full release.

### DBIE (not checked yet)

- `https://data.rbi.org.in/` loads (50 KB HTML). The download or API route for sectoral bank credit is still to be found. Next spike.

## Nifty 500 constituent file (observed)

- `GET https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv` returns `200 application/octet-stream`, 32.8 KB.
- `robots.txt` allows everything except four unrelated index pages. **The site's terms of use still need reading** before the ingest is automated. Until then, monthly manual upload, as the main plan says for Nifty valuation files.
- Columns: `Company Name, Industry, Symbol, Series, ISIN Code`. **501 rows** today (500 plus one extra; check against the March and September rebalancing notes).
- The `Industry` column has **20 values**: Financial Services 98, Capital Goods 70, Healthcare 44, Automobile and Auto Components 40, Fast Moving Consumer Goods 28, Chemicals 26, Information Technology 25, Consumer Services 23, Metals & Mining 20, Power 19, Oil Gas & Consumable Fuels 19, Consumer Durables 16, Services 14, Realty 14, Construction 13, Telecommunication 11, Construction Materials 11, Textiles 5, Media Entertainment & Publication 4, Diversified 1.
- This confirms the plan: Financial Services (98 names) must be split by hand into banks, NBFCs, insurance and capital markets. Capital Goods (70) may need a split as well.
- ISIN is present, so the join to Upstox instruments is direct.
- Fixture: `spikes/research-sources/fixtures/nifty500-head.csv`.

## AMFI market-cap categorisation (not found)

- AMFI moved to a new site (also noted in the AMFI spike). The old `research-information/other-data/categorization-of-stocks` page returns 404 and the sitemap has no replacement.
- **Fallback:** Kushagra downloads the half-yearly list (published in early January and early July) and uploads it. If the file cannot be found at all, rank the Nifty 500 by six-month average market cap from Upstox data, which is the method SEBI's definition uses.

## NSDL FPI by sector (observed)

- `https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx` lists 355 fortnightly reports back to 2014.
- Each is one HTML page, for example `Fortnightly_Sector_wise_FII_Investment_Data/FIIInvestSector_Oct312026.html`. The latest today is **31 Oct 2026**.
- File names are not uniform: older ones use `FIIInestSector_` (a typo) and newer ones `FIIInvestSector_`. Read the links from the index page, never build them.
- NSDL's sectors are its own list. They need a mapping table to our sectors.
- Terms of use still to read before automating; manual upload is the fallback.

## Open items for the next spike

1. RBI DBIE: route for sectoral deployment of bank credit, repo rate history and the USD/INR reference rate.
2. MOSPI: WPI and national accounts (GVA by sector) endpoints.
3. Terms of use for niftyindices.com and NSDL's FPI reports.
4. AMFI's market-cap list on the new site.
5. A FRED API key from Kushagra.
6. Upstox fundamentals coverage for all 500 names (needs the Analytics Token; Phase 0 item 1).
