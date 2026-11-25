# AlphaPulse: top-down research funnel

_Drafted 17 Nov 2026. Companion to `docs/plan-fable.md`. Decisions recorded 17 Nov 2026 (see the last section)._

> **Status on 25 Nov 2026: paused.** Kushagra paused the funnel on 24 Nov 2026, when fund picks replaced it as the way the app recommends.
>
> - What was built is kept in the backend, and its jobs still run.
> - The Sectors, Screen, Candidates, Dossier and Journal screens are under Settings, Advanced. The Sources, Themes and Review screens and the research reports card were removed from the frontend. Their routes and tables remain.
> - No funnel item is next unless Kushagra asks. `PROGRESS.md` says which of phases R0 to R8 are built.
> - `docs/OVERVIEW.md` says what the app does now.

## The idea

Kushagra wants to build a stock portfolio top-down, in five steps:

1. **Global macro.** Fetch reports from the World Bank, IMF, RBI and the Government of India. Find the sectors and areas likely to see movement or volatility because of global factors, geopolitical or otherwise.
2. **India.** Re-read the RBI and Government of India material to find the Indian industries or sectors where a move is coming, has just come, or a big move has only just started.
3. **Sector scoring.** Analyse each sector in depth and weight it with a **Z-score**.
4. **Sector metrics.** Build a specific metric for each sector, using definitions that are published and widely used.
5. **Companies.** Filter the Nifty 500 by market cap, gather equity research reports on the companies that pass, and research them in depth.

This document turns that into something AlphaPulse can run repeatedly, show every step of, and check against what actually happened.

## Design principles

These carry over from the main plan.

- **A funnel of stored runs.** Each step writes a dated, versioned result. A later step reads the earlier result, not live data, so any shortlist can be traced back to the reports and numbers behind it.
- **Nothing hidden.** Every score opens to show raw value → Z-score → weight → contribution. Every macro claim links to the exact page and quote in its source document.
- **AI reads, numbers decide.** A language model reads long reports and *proposes* themes and extracted figures, each with a page and a verbatim quote. Kushagra accepts, edits or rejects them, as with rule proposals. All scoring after that is plain, deterministic arithmetic.
- **Suggestions, never orders.** The output is a shortlist, theses and suggested weights. They flow into the watchlist, rule proposals and suggestions that already exist.
- **Same sourcing rules.** Official APIs and files, Upstox, and documents Kushagra downloads himself. No scraping of NSE, Screener, Tickertape, Trendlyne, Moneycontrol or ET.

## The funnel at a glance

```
L1  Global macro      World Bank, IMF, FRED, commodity prices + IMF/WB reports
        │             → global THEMES (e.g. "crude falling", "US rates falling")
        ▼
L2  India macro       RBI, MOSPI, Budget, Economic Survey, PIB + RBI/GoI reports
        │             → India THEMES + hard activity data per industry
        ▼
    Theme → sector exposure matrix (editable)
        ▼
L3  Sector scoring    ~25 sectors × 7 factors → robust Z-scores → composite Z
        │             + stage: not started / starting / underway / fading
        ▼             → selected sectors + sector weights
L4  Sector metrics    metric set per sector (Tier A computed, Tier B from documents)
        ▼
L5  Universe screen   Nifty 500 → selected sectors → AMFI cap bucket → liquidity
        │             → quality gates → within-sector Z → top K per sector
        ▼
L6  Deep research     broker reports, annual reports, concall transcripts
                      → dossier, thesis, decision → watchlist / candidate / reject
```

## L1 and L2: macro inputs

Two kinds of input, handled differently.

### Structured series (numbers, through APIs or official files)

| Source | What | Access | Cadence |
|---|---|---|---|
| World Bank WDI and Pink Sheet | Global growth, trade; monthly commodity prices (crude, metals, fertiliser, food) | WDI REST API (no key); Pink Sheet monthly XLSX | Monthly / annual |
| IMF | WEO growth and inflation projections by country; primary commodity prices | IMF Data API (SDMX 3.0), no key | Apr and Oct (+ Jan, Jul updates) |
| FRED (St. Louis Fed) | US policy rate, US 10-year yield, dollar index, Brent | REST API, free key | Daily |
| RBI DBIE | Repo rate, **sectoral deployment of bank credit**, money supply, forex reserves, USD/INR reference rate, services exports | DBIE downloads / API (verify) | Monthly |
| MOSPI | CPI, **IIP by industry and use-based class**, GDP and **GVA by sector** | eSankhyiki API (verify) or official release files | Monthly / quarterly |
| Office of the Economic Adviser | Eight core industries index (coal, crude, gas, refinery, fertiliser, steel, cement, electricity) | Official release file | Monthly |
| Ministry of Commerce | Merchandise exports and imports by commodity | Official release files | Monthly |
| GST Council / PIB | GST collections | Press release | Monthly |
| NSDL | FPI net investment by sector | Fortnightly file (automated only if terms allow; else manual upload) | Fortnightly |

Stored in `macro_series` and `macro_observation`, as the existing `macro_snapshot` is. Each observation keeps its **release date** as well as its period, so later backtests only use what was known at the time.

**Built (21 Nov 2026): the IMF WEO through the IMF Data API.** The weekly `macro_imf` job reads real GDP growth, CPI inflation and the current account balance for India, the US, China and the world from the public WEO dataset (IMF.RES:WEO) in one SDMX request, because DataMapper's API stopped answering. Projected years are stored like past ones, and a new WEO that changes a value adds a row, so a backtest reads the projection known at the time. IMF.RES:WEO changes only at the April and October WEO; the January and July updates are not in it.

### Documents (text, read by the extraction step)

| Publisher | Documents | When |
|---|---|---|
| IMF | World Economic Outlook, Article IV report on India, Regional Economic Outlook (Asia-Pacific) | Apr, Oct; Article IV yearly |
| World Bank | Global Economic Prospects, India Development Update | Jan, Jun; about twice a year |
| RBI | Monetary Policy Statement and MPC minutes, Monetary Policy Report, Financial Stability Report (sector credit quality), Bulletin "State of the Economy", Annual Report | 6 MPC meetings; FSR Jun and Dec; Bulletin monthly |
| Government of India | Union Budget (sector allocations, capex), Economic Survey, Ministry of Finance Monthly Economic Review, PIB releases (PLI schemes, cabinet approvals, tariff and duty changes) | Feb; Jan/Feb; monthly; continuous |

- **Fetching:** official RSS where offered (RBI, PIB already in the main plan), direct download from official pages where the terms allow, manual upload otherwise. Every file becomes a `source_document` with its hash in `raw_artifact`.
- **Parsing:** PDF to page-numbered text. Tables are kept as tables where the parser manages it; the Phase R0 spike checks quality on one RBI, one IMF and one Budget document.

### Themes: what the extraction step produces

A **theme** is one macro driver with a direction. Examples: "crude oil falling", "US rates falling", "China+1 supply shift", "US tariffs on Indian exports", "government capex rising", "GST rate cuts on consumer goods", "weak monsoon risk".

The extraction step reads each new document and proposes themes in a fixed schema:

| Field | Meaning |
|---|---|
| `title`, `geography` | Short name; global or India |
| `driver` | rates, inflation, growth, commodity, currency, trade, fiscal, regulation, geopolitics, weather |
| `direction` | Up or down |
| `horizon` | Under 6 months, 6–18 months, over 18 months |
| `stage_hint` | Emerging, underway, mature, fading |
| `affected_sectors` | Each with a sign (+/−) and a one-line reason |
| `evidence` | One or more `{document, page, verbatim quote}` |

**Safeguards on AI output:**

- Every quote is checked against its stored page under `quote-check/1`: only whitespace may differ, PDFium's line-end mark reads as a hyphen, and the quote must stand as whole words and numbers. A quote not found, or found only inside a longer word or number, rejects the proposal automatically, and the rejection is logged. No fuzzy match: a 0.9 similarity rule accepted altered numbers in the R0 spike. A match shows the text is on that page, never which year, column or claim a number belongs to.
- Pages containing Unicode default-ignorable or unassigned characters, format characters or non-whitespace controls other than the reader hyphen mark are unsupported by this first quote policy. They return an explicit refusal for manual PDF review, never a successful match.
- Nothing proposed counts until Kushagra accepts it. On accepting, he sets the theme's **strength** from −2 to +2. The model's suggestion is shown but is only a starting value.
- If a newer document says the same thing, it is added as further evidence on the existing theme rather than as a duplicate.
- A theme has a review-by date (default 3 months). If no newer document or data confirms it by then, its strength halves and it is flagged.

**Built first by hand (18 Nov 2026).** Before the extractor exists, Kushagra enters themes himself on Research → Themes, and each needs at least one quote that passes `quote-check/1` on a stored page. Strength is a whole number from −2 to +2. A lapsed review halves it once, computed when read from the IST day, until the next review sets a new strength and day; it does not keep halving. Retiring a theme makes it count for nothing and keeps it with its quotes. A newer quote is added to an existing theme; a second theme with the same title in any case is refused.

### Theme → sector exposure matrix

This is the bridge from macro to sectors. It is a table of themes × sectors with values from −2 to +2. For example, "crude falling" might be +2 for paints, aviation and oil marketing companies, +1 for tyres and −2 for upstream oil.

- Seeded by hand for the first themes. After that, the extraction step proposes rows with a reason per cell, and Kushagra accepts or edits them.
- **Macro tailwind for a sector** = Σ over active themes of (theme strength × exposure). This becomes factor 1 in L3.
- The drawer for any sector shows which themes contributed and by how much.

**Built by hand (18 Nov 2026).** Each exposure is a whole number from −2 to +2, never 0 (no row means no exposure), with a reason. The tailwind is computed when read from each active theme's counted strength (half once its review lapses), so it moves with the calendar. R5's research runs will store the values they used.

### Hard activity data per sector

A mapping table links each sector to the official series that measure its real activity, where one exists:

| Sector | Series |
|---|---|
| Banks, NBFCs | RBI non-food credit growth; sector credit for retail, MSME, industry |
| Cement, steel, power, coal, refining | Core industries index components |
| Capital goods | IIP capital goods; Budget capex |
| Consumer durables, FMCG | IIP consumer durables and non-durables |
| Autos | IIP motor vehicles |
| Real estate | RBI housing credit |
| IT services | RBI services exports |
| Pharma | Drug and pharmaceutical exports |

**Activity acceleration** = latest 3-month average growth minus 12-month average growth. A sector without a series simply skips this factor.

**Built (19 Nov 2026).** Kushagra chooses one series per sector on the Sectors screen, from MOSPI's IIP indices and real GVA by quarter, starting from suggestions in `alphapulse/scoring/activity.py`. Growth is on the same period a year earlier, worked out from the levels known at the moment asked; a quarterly series has one quarter in the 3-month window and four in the 12. The RBI and trade series in the table above are not stored yet, so their sectors skip this factor.

## L3: sector scoring with Z-scores

### Sector taxonomy

- Start from the industry classification in the official Nifty 500 constituent file (about 21 sectors such as Capital Goods, Healthcare, FMCG).
- **Split Financial Services**, which is too broad, into private banks, PSU banks, NBFCs, insurance and capital markets. Split others only where it matters. Target: about 25 sectors.
- The mapping of each stock to a sector is a table Kushagra can edit. The R0 spike checks whether Upstox supplies a finer industry code that would save hand-mapping.

### Sector index

AlphaPulse builds its own market-cap-weighted index for each sector from the constituents' Upstox daily bars, so prices and taxonomy always match. Official NSE sector indices from Upstox serve as a cross-check where one exists.

**Built (20 Nov 2026).** AlphaPulse has no share counts, so a member's units are its average market cap on the AMFI list in use (column J) divided by its mean adjusted Upstox close over that list's six months: constant implied shares. A sector's level is the sum of units times close over its current Nifty 500 members, so a return is buy-and-hold on those shares. A close is the latest bar on or before the day asked and at most 7 days older. A member off the list, or with no bar in its six months, has no units and is counted. The NSE sector index cross-check is not built. The daily bars job also stores bars for watched names and tracked gold and silver ETFs outside the index (21 Nov 2026); none of them enters a sector index, breadth, a research run or the screen, which read the Nifty 500 members only. Nor do the six market indices it stores for the Market strip (21 Nov 2026), which sit in `index_bar` beside the Nifty 500.

### Factors

| # | Factor | Measure | Z type |
|---|---|---|---|
| 1 | Macro tailwind | Σ theme strength × exposure (from L1/L2) | Across sectors |
| 2 | Activity acceleration | 3-month vs 12-month growth of the mapped official series | Across sectors |
| 3 | Earnings momentum | Aggregate TTM revenue and profit growth of constituents, and its change from last quarter (Upstox fundamentals) | Across sectors |
| 4 | Relative strength | 6- and 12-month return vs Nifty 500, skipping the latest month | Across sectors |
| 5 | Valuation | Aggregate earnings yield (Σ profit ÷ Σ market cap) vs the sector's own 10-year history; cheaper scores higher | Against own history |
| 6 | Breadth | Share of constituents above their 200-day average, and its 1-month change | Across sectors |
| 7 | Foreign flows | FPI net buying over 3 months as % of sector market cap (NSDL) | Across sectors |

Aggregate earnings yield is used instead of P/E because loss-making companies break a P/E average.

### Z-score mechanics

- **Robust Z-scores.** With only about 25 sectors, one outlier distorts a mean and standard deviation. Use `(x − median) / (1.4826 × MAD)`, then clip at ±3.
- **Two kinds.** "Across sectors" compares one sector with the others on the same date. "Against own history" compares a sector with its own past (only valuation, since sectors have different normal valuations).
- **Composite** = Σ (factor weight × factor Z), divided by the sum of weights used. Missing factors are left out and the remaining weights rescaled; the sector is marked "partial".
- **Factor weights are data.** Default: equal. They are editable in Settings and recorded with each run.
- **Z-score trend.** Change in composite over 1 and 3 months. A rising composite shows momentum building before the level is high.

**Built (19 Nov 2026), for factors 1 and 2, and factors 3, 4 and 6 (20 Nov 2026).** Relative strength is the mean of the 6- and 12-month excess returns of the sector index over the Nifty 500, both windows ending a month before the run, in percentage points. Breadth counts each current Nifty 500 member equally. A member is above on a day when its close (the latest bar on or before the day, at most 7 days older) is strictly above the mean of the 200 daily closes ending with it. Only members with such a close and 200 bars on both the run's IST date and a month before count. The level is the percent of them above now, the prior the percent above a month before, and the factor is the mean of the level and its change (level minus prior), in percentage points. Earnings momentum is built from annual statements for now (method `annual/1`), because TTM growth on a year earlier needs 8 stored quarters, which AlphaPulse holds after the Sep 2027 results. Each basis offers a member's newest yearly statement, as known at the run's moment, with revenue and net profit for it and for the year 12 months before; the newer of the two counts, consolidated on a tie and never mixed, and the member counts when that year ended at most 18 months before the run's month. The `fundamentals` job reads standalone statements whenever consolidated ones are missing or stale, so a company whose consolidated accounts stopped years ago still counts. A sector's factor is the mean of the growth of its counted members' summed revenue and summed net profit, in percent, so a company weighs by its size; with prior net profit summing to 0 or less it has no value. The TTM reader will replace it under its own method label, and its change from last quarter with it. A research run stores each sector's raw value, the center and scale its Z came from, the Z, the contribution and the inputs behind the raw value, so a past run never changes when a theme or series does. When more than half the sectors share the median, the MAD is 0, so the scale falls back to 1.253314 times the mean absolute deviation; fewer than 5 usable values give a factor no Z. A factor with no Z is left out of every composite and the weights rescale; a sector is partial when it lacks a Z for a factor the run weighed for others. A run whose method, weights and readings match the latest run is not stored again. Weights are edited on the Sectors screen rather than a Settings screen.

**Valuation built, interim (20 Nov 2026).** Factor 5 is scored against each sector's own history (method `ey-own-history/1`), but the history is what the stored yearly statements reach, about 3.5 years, not 10. At each month end the earnings yield is a constant set of today's members' summed net profit over their summed market cap (implied units times the close). A year's profit counts from 2 months after it ends, the results deadline, an assumption about when it became public. The set is the members with units, a close and a known profit at every month end of the window, which shrinks from the oldest end until 80% of the members with units qualify; a sector with fewer than 25 month ends has no value. The newest month is the raw value, and the months before it give the median and the scale (MAD, or mean absolute deviation when that is 0), so a sector scores alone, with no minimum of 5 sectors. A 10-year reader replaces it under its own method label.

**Z-score trend built (20 Nov 2026).** Each sector's trend is its composite less the composite in a base run, computed when a run is read and never stored. The 1-month base is the newest run taken by the IST end of the day one calendar month before the run, the day clamped to a shorter month's end, and the 3-month base the same three months before; an unchanged reading writes no run, so that run stands for the day. Composites from different factor sets are not comparable, so a base counts only when both runs used the same scoring method and weighed the same built factors at the same weights. Otherwise the trend is empty, the base run is still named, and the reason says what differed. The Sector scores card shows both trends beside the composite and names the base runs under the table.

### Stage: has the move started?

This answers "about to move, just moved, or the big move has only just started". It combines price and fundamentals for each sector. **RS** is the sector index divided by the Nifty 500.

- **RS trend:** RS divided by its own 26-week average. Above 1 means the sector is outperforming.
- **RS momentum:** 4-week change in RS trend. Above 0 means it is improving.

| RS trend | RS momentum | Stage |
|---|---|---|
| Below 1 | Rising | **Starting:** still behind the market, but turning |
| Above 1, for 8 weeks or fewer | Rising | **Just started** |
| Above 1, for more than 8 weeks | Rising | **Underway** |
| Above 1 | Falling | **Fading** |
| Below 1 | Falling | **Not started / lagging** |

A sector is flagged **early** when it is Starting or Just started *and* factors 2 or 3 (real activity or earnings) are positive. In other words, the price is turning and the fundamentals back it. This is our own simple version of a relative-rotation chart, and the Sector screen draws it.

**Built (20 Nov 2026).** A research run stores each sector's stage at the latest Friday on or before its IST date. A sector's weekly return is its own index (today's members with units and a close at both Fridays) and RS chains sector over Nifty 500 back from that Friday until a week either side has no return, at most 77 weeks. RS trend is RS over its mean across the 26 weeks ending that week, rounded to 4 places, momentum is the trend less the trend 4 weeks before, and weeks above counts the weeks ending now with a trend above 1, at most 52. A trend of exactly 1 is not above and a momentum of exactly 0 is not rising. With fewer than 30 weekly RS values a sector has no stage and the run says why. Early reads the Z of activity acceleration and earnings momentum in the same run, so earnings momentum counts once it is built. The Sector scores card shows the stage with an Early badge and the drawer shows the readings behind it. Research → Sectors draws the rotation chart for the run selected in Sector scores: RS trend against RS momentum, crossing at 1 and 0, each quadrant named by its stage and each early sector ringed.

### From Z-scores to sector weights

A Z-score can be negative, so it cannot be used as a weight directly. Two modes, chosen in Settings:

- **Concentrated (default for a 20–50 stock portfolio):** select the top N sectors by composite (default N = 6), plus any "early" sector with a positive composite. Weight among them with `wᵢ ∝ exp(λ·zᵢ)`, with λ = 0.5 by default. The exponential keeps every weight positive and needs no arbitrary clipping. Cap each sector at 30%.
- **Benchmark tilt:** start from each sector's weight in the Nifty 500 (bᵢ) and use `wᵢ ∝ bᵢ·exp(λ·zᵢ)`, between 0.5× and 2× the benchmark weight.

The drawer shows the formula, λ, every Z-score and the weight that came out of it.

**Built (20 Nov 2026).** The weights are computed when a run is read, under the settings in force then, and never stored. Settings are edited on the Sectors screen: the mode, N (1 to 24), λ (0 to 2, 2 places) and the sector cap (a whole percent from 5 to 100); the tilt bounds stay at 0.5× and 2×. Concentrated takes the top N by composite, ties in funnel order, plus every early sector with a composite above 0, and says which. A sector without a composite is never selected. When N sectors at the cap fall short of 100%, each sits at the cap and the rest is shown as unallocated cash. Benchmark tilt reads bᵢ as the sector's share of Σ units × close over the Nifty 500 members with units and a close on the run's IST date; a sector without a composite counts its Z as 0. A capped or bounded weight is clip(t·rawᵢ, lowᵢ, highᵢ) with the one t that sums to 100%, which is what setting each sector outside its bound at it and spreading the rest in proportion converges to. Weights are shown to 2 places by largest remainder, so they and the unallocated share sum to exactly 100.00%. The Sector weights card shows the formula, λ, each composite, its exp term, bᵢ in tilt mode, the weight and why the sector is held. **Built (21 Nov 2026):** a selected sector the screen can shortlist no name in (no member can have a company score, or none passed the screen in this run) gets no weight in concentrated mode and the other selected sectors share it by exp(λz) under the same cap, with no other sector brought in; it stays listed with 0.00 and "no weight: <reason>". Benchmark tilt keeps its weight, since that book follows the index, and the proposal leaves it unallocated. The weights are computed when read, so past runs' weights and proposals moved with this.

## L4: sector-specific metrics

Companies are compared **within their own sector**, never across sectors. A bank and a cement maker share almost no useful metrics.

Each sector has a metric set stored as a YAML file in the repo (`research/sector_metrics/<sector>.yaml`): id, label, formula or source, direction (higher or lower is better), weight, minimum history, and a note on where the definition comes from.

**Tier A: computed from Upstox fundamentals** (all non-financial sectors)

- Revenue and EPS growth (3- and 5-year), ROCE, ROE, EBITDA margin and its trend, debt to equity, cash conversion (operating cash flow ÷ EBITDA), share dilution, promoter holding and pledge.
- Financials get their own set: ROA, ROE, book value growth, and leverage where it can be computed.
- **Built, storage only (20 Nov 2026).** The `fundamentals` job keeps every yearly income statement, balance sheet and cash flow line Upstox sends (`fundamental_snapshot`, keyed by statement), EPS basic and diluted in rupees (`per_share_snapshot`) and the quarterly shareholding by holder category in percent (`shareholding_snapshot`), each revision by when it was first seen. No metric reads them yet. What Upstox sends limits the list above: there is no borrowing, interest, depreciation, capex, cash balance or share count line, so debt to equity, ROCE, EBITDA (and so cash conversion) and dilution need another source or a proxy (implied shares are profit after tax over EPS), and there is no pledge figure, so the pledge gate has no data. Total equity ("Equity Capital"), total assets, total liabilities, profit before tax, tax, profit after tax, EPS, operating cash flow and the promoter holding are there; banks send only total assets, equity and their sum on the balance sheet, and insurers only current assets and liabilities.

**Tier B: sector KPIs taken from documents** (results presentations, annual reports, broker reports)

| Sector | Example KPIs |
|---|---|
| Banks | NIM, gross and net NPA, CASA ratio, credit cost, capital adequacy, loan growth |
| NBFCs | AUM growth, credit cost, cost of funds, stage-3 assets |
| Insurance | VNB margin, persistency, solvency ratio |
| IT services | Constant-currency growth, EBIT margin, deal wins (TCV), attrition |
| Cement, steel | EBITDA per tonne, capacity utilisation, volume growth |
| Capital goods, infra | Order book ÷ sales, order inflow growth |
| Autos | Volume growth, EBITDA per vehicle, EV share |
| FMCG | Volume growth, gross margin |
| Pharma | US revenue share, R&D % of sales, regulatory status of key plants |
| Real estate | Pre-sales, collections, net debt |

Tier B figures come from the same extraction step as macro themes, with the same page-and-quote check. They are marked "extracted" until Kushagra verifies them. When the latest figure is older than 2 quarters, the metric is marked stale and given less weight.

**Company score** = robust Z-score of each metric within its sector, weighted per the YAML file, using the same rules as L3.

**Built (20 Nov 2026): Tier A metrics, metric sets and company scores.** The sets are YAML files in `backend/src/alphapulse/companies/sets/` (not `research/sector_metrics/`, so they ship with the package): banks, NBFCs, insurance, capital markets, IT, healthcare, capital goods, construction materials, autos and FMCG, and `default.yaml` for every other sector. An entry names a Tier A metric from the registry, or a Tier B KPI listed as not available until extraction, with a weight from 0 to 10, minimum years and a source note; label, unit, direction and formula come from the registry. Loading refuses a metric that does not apply to a sector the file serves. Built Tier A metrics: revenue and diluted EPS 3-year CAGR, ROE, ROA, operating margin and its 3-year change, liabilities to equity (for debt to equity), 3-year cash conversion (operating cash flow over operating profit, for OCF over EBITDA), 3-year share dilution from implied shares (profit after tax over basic EPS), promoter holding change over 4 quarters, and book value 3-year CAGR for financials. Not built: 5-year growth (Upstox sends 4 years), ROCE, EBITDA and pledge, which need lines Upstox does not send. Values are those known at the moment asked, on the basis and latest year earnings momentum uses, and a latest year over 18 months old makes every statement metric missing. The company score is computed when read: each metric's robust Z across the sector's current Nifty 500 members with a value (at least 5), clipped at ±3 and signed so higher is better, and the composite Σ weight × Z over the weights of the metrics with a Z, partial when a company lacks one that others have. Research → Sectors shows it per sector. Stale Tier B figures and verification of extracted figures are not built. The screen's step 6 ranks by this score (L5).

**Built (20 Nov 2026): EPS on one share basis.** The `fundamentals` job keeps every corporate action Upstox lists (only the last 12 months), and EPS growth and share dilution read each company's EPS on the share basis of its newest year: a stored bonus or split is placed at the pair of years whose implied shares rise by its ratio, the older year ending before the ex-date and the newer one's filing able to come after it, and the years before are divided by it. A rise in implied shares of 1.2 times or more that no stored action explains, or an action that cannot be placed, leaves both metrics without a value for the 3 years it falls in, with the reason, until that year leaves the window. Both metrics weigh again in every set. An adjusted value says which action it was adjusted for. **Built (21 Nov 2026): older actions from an NSE file.** Kushagra downloads NSE's corporate actions CSV for equities and uploads it on Portfolio, Import or with `alphapulse corporate-actions import`. Each bonus and split for an instrument AlphaPulse keeps is stored beside Upstox's, an action Upstox already lists the same way is not stored twice, and one the sources state differently is a dispute that adjusts nothing and leaves EPS across it without a value. Lines that cannot be read or matched are kept with the reason and shown after the upload.

## L5: universe screen

Each step records how many companies went in and came out, and why each one dropped out. The Screen screen shows the counts, and any dropped name can be opened to see the reason.

1. **Nifty 500, point in time.** From the official constituent file, stored with its date. The list changes in March and September.
2. **Selected sectors** from L3.
3. **Market-cap bucket** from **AMFI's half-yearly list**: large is ranks 1–100, mid is 101–250, small is 251 and below. This is the official SEBI definition. Large and mid caps pass, with the bucket shown. **Small caps pass only through a stricter gate:** a ₹25 crore liquidity floor, and only in sectors that are top-ranked or flagged early. An optional target mix applies at the portfolio step.
   - **As built (manual upload, Nov 2026):** there is no `cap_bucket` table. Each AMFI file is kept whole as a list (`cap_list`, one row per file content), its companies (`cap_list_entry`, every ISIN AMFI ranks, with rank, category and average as published) and each upload (`cap_list_capture`). The bucket for a name at a moment is read from the list in use then: the latest six-month period among the lists captured by that moment, then its latest capture. It is matched by exact ISIN and never copied onto instruments, so a name whose ISIN AMFI lists differently shows as not in the list.
4. **Liquidity:** median 20-day traded value above a floor (₹10 crore for large and mid caps, ₹25 crore for small caps), computed from Upstox bars.
5. **Quality gates** (hard filters, all editable): negative operating cash flow in 3 of the last 5 years; promoter pledge above 25%; debt to equity above a per-sector limit (not for financials); a stated auditor concern (set by hand).
6. **Within-sector score** from L4, then the **top K per sector** (default 5). That gives a shortlist of about 25–35 names.

**Built (20 Nov 2026), steps 1 to 4.** The screen is worked out for one research run when it is read, never stored, under the allocation settings and liquidity floors in force then, so a change of either changes what a past run shows. Step 1 takes the Nifty 500 members on the run's IST date, in their current sectors. Step 2 keeps the sectors the run's sector weights hold: in concentrated mode the top N and the early sectors with a composite above 0, in benchmark tilt every sector with a Nifty 500 weight. Step 3 reads AMFI's published category from the list in use at the run's moment; a small cap passes only in a sector in the top N by composite or flagged early, whatever the mode, and a name the list lacks drops. Step 4 is the median of the newest 20 daily close × volume values, in crore, on or before the run's IST date and all within the 40 calendar days ending on it; with fewer than 20 the name drops as not enough recent trading. The floors are ₹10 crore for large and mid caps and ₹25 crore for small caps, whole crore from 1 to 1000, edited on the Screen screen. Each name stops at its first failed step with the reason in words and numbers.

**Built (20 Nov 2026), steps 5 and 6.** The gates and K are in the same screen settings, audited, and the auditor concerns are those set when the screen is read. Each gate judges a company from what was known at the run's moment and says why; a gate without the data to judge lets it pass with a note. Negative operating cash flow reads the yearly summary on the basis and up to the year L4 uses, and drops a company negative in at least the set count (3 by default, 1 to 5) of its newest 5 stored years; with fewer years stored than the count it cannot fail. Debt to equity stands in as total liabilities to equity, the L4 metric, against a limit per non-financial sector (4.0 by default, 0.1 to 100); equity that is not positive fails whatever the limit. Neither applies to banks, NBFCs, insurers or capital-market firms, and either can be turned off. Promoter pledge has no source (Upstox sends none) and drops no one. An auditor concern is a reason Kushagra sets by hand on the Screen screen; while it is set the company drops. Step 6 scores each company that passed the gates against every member of its sector at the run's moment (L4), keeps the top K (5 by default, 1 to 20) by composite, ties by symbol, and drops a company without a composite. The shortlist shows each name's sector rank against the whole sector, so a name can be kept from below rank K when one above it failed a gate.

## L6: equity research and deep dive

### Inputs

- **Broker research reports** that Kushagra downloads and uploads. Many Indian brokers publish free reports. They stay in AlphaPulse and are never shared.
- **Company documents:** annual reports, results presentations and earnings-call transcripts, downloaded from the company's investor page.
- **Already in AlphaPulse:** Upstox fundamentals and shareholding, price history, and news from the last 7 days.

### Extraction per research report

The schema has: rating, target price and horizon, estimates for the next two years (revenue, EBITDA, EPS), thesis points, risks, Tier B KPIs and management guidance. Each item has a page and a quote, and goes through the same check and review queue.

### Research tab on the Dossier

- **Consensus table** across uploaded reports: rating, target price, estimates and report date. Reports older than 6 months are greyed out. It is a "consensus" of Kushagra's uploads only, and the screen says so.
- **Peer view:** the company's metrics against its sector median, with its rank.
- **Valuation:** P/E and earnings yield against the company's own history; a simple reverse DCF ("the current price assumes X% growth for 10 years"); upside to the median target.
- **Red flags:** pledge trend, promoter selling, rising receivables or inventory days, related-party notes, auditor changes.
- **Thesis template:** why this company, why now (link to the sector stage and themes), what must go right, what would prove the thesis wrong, and the exit triggers.
- **Decision:** reject (with reason), keep researching, or **candidate**.

**Built (20 Nov 2026): the candidate board and thesis, on Research → Candidates rather than a Dossier tab for now.** A shortlisted company not started is screened, worked out when read from the shortlist of the newest run (or a run given) under the settings in force. Starting research stores a candidate, from the shortlist or for any company in the Nifty 500 list, with the run it started from. It moves from researching to candidate or rejected, from candidate to watchlist, researching or rejected, from watchlist to candidate or rejected, and from rejected back to researching. A candidate needs why this company, why now and what would prove the thesis wrong, and keeps them; a rejection needs a reason. The thesis is one current version per candidate with its history in the audit log, like every state change. Beside it, read live: the sector's composite, stage and early flag in the newest run and in the run research started from, the company score and rank in its sector now (L4), and where the company stands in the newest screen (L5). Why now shows the sector stage; themes, the consensus table, peer view, valuation and red flags wait for research report extraction and the Dossier tab.

**Built (20 Nov 2026): research reports entered by hand and the consensus table, in the candidate sheet for now.** Broker reports are confidential and never go to OpenAI, so Kushagra enters each one from a stored document, as themes were entered before the extractor. A report is one document on one company: broker, report date (an IST day), the broker's rating word mapped to buy, add or accumulate, hold or neutral, reduce, sell or not rated (since 23 Nov 2026 a relative word has a default, Outperform and Overweight as buy and Underperform and Underweight as sell, which a bucket he chooses overrides), an optional target price with an optional horizon, and estimates by fiscal year for revenue, EBITDA and PAT in crore and EPS in rupees. Each of these figures has a page and a quote that passes `quote-check/1` on a page of the report's own document, or the report is refused. Edits and deletes are audited with the whole report before and after. The consensus is computed when read: every report newest first with its upside from the latest stored close, reports dated over 6 months before today greyed out as stale, and a summary of the current ones (count, ratings by bucket, median target and its upside), which the screen calls a consensus of his uploads only. Thesis points, risks, Tier B KPIs and guidance are later figure kinds. The tables are `research_report` and `report_figure` (the plan's `report_extract`).

**Built (20 Nov 2026): the Dossier and its Research tab.** Research → Dossier finds a Nifty 500 company by symbol or name and shows it read now: its header (sector, AMFI bucket, latest close, candidate state), the peer view (each metric of the sector's set with the company's value, Z, weight, the sector median over members with a value and its rank, and the company score and rank), valuation against its own history (monthly P/E and earnings yield from each month end's close and the newest yearly basic EPS known two months after its year, on the newest year's share basis, with today's value against the median and its percentile, as a chart and a table, and no history where the stored years are not on one share basis), a reverse DCF on a per-share basis (the EPS growth for 10 years that, with a terminal value, is worth the price at a discount rate and terminal growth Kushagra sets, 12% and 5% by default), red flags with each rule and its numbers (promoter holding falling, two stand-ins for rising receivables or inventory days that do not apply to financials, and the auditor concern; pledge, related-party notes and auditor changes are listed as needing a source or extraction) and the thesis, read only. The consensus of Kushagra's hand-entered reports (#61) shows under valuation (#65), read only, with every report newest first and the median target's upside beside the reverse DCF once a report is current; reports are added and edited on the candidate sheet. The current-assets stand-in reads current assets less the cash flow's year-end cash, falling back to all current assets, and saying so, where a year's cash is missing. The Chart, News and Your side tabs are planned.

**Built (21 Nov 2026): the Dossier's News tab.** It lists the company's news of the last 7 days as Upstox sent it (heading, summary, link and time), read from what the `news_upstox` job stored. Upstox is asked only about names held, on the watchlist or in research, candidate or watchlist state (held names since 21 Nov 2026), so the tab says when the company is not one of them. The Today screen (21 Nov 2026) shows the newest research run's top sectors with their stage, the shortlist count and the board's counts by state, each linking to its screen. The Research → News screen shows the same items with the official SEBI, RBI and PIB feeds.

### What a candidate triggers

- It joins the watchlist, tagged with the sector, the themes and the thesis.

**Built (20 Nov 2026): the end-of-day watchlist (main plan item 25 without the live feed).** Moving a candidate to watchlist puts it on the Watchlist screen in the long-term book in the same step, and moving it out of watchlist on the board takes it off; the screen shows its sector and candidate state and links its thesis on the board and its Dossier. Names can also be added by hand from any instrument with stored daily bars, in either book with a note, up to the plan's 50. Each row is read from the whole stored history at the end of the day: the latest close, change over 1 day, 1 month and 3 months, distance from the 52-week high and low, RSI(14), ATR(14) as a percent of the close and the close against EMA(50) and EMA(200), each opening its working. Themes beside a watched name and its rule proposals are not built yet.
- It gets **rule proposals** through the existing flow: thesis re-check each quarter, alerts on its "proves me wrong" metrics, and a price or valuation entry zone.
- When Kushagra buys it, the thesis carries over to the holding.

## Portfolio proposal (optional final step)

- **Sector targets** from L3 (concentrated or tilt mode).
- **Stock weights within a sector:** equal by default, or weighted by company score.
- **Caps:** 8% per stock and 30% per sector by default, plus an optional large/mid/small target mix.
- **Compared with current holdings:** the drift between target and actual feeds the existing "allocation drift from target" portfolio rule, which creates suggestions.
- **Existing holdings in low-scoring sectors** get a "review the thesis" proposal. They never get an automatic sell suggestion.

**Built (20 Nov 2026), except the holdings parts.** The proposal is computed when read, on Research → Candidates, for a research run (the newest unless chosen) under the allocation and proposal settings in force. Its names are the candidate and watchlist names in their current sectors, or the run's shortlist as a preview. Within a sector each weighs equally or in proportion to exp(company composite at the run's moment); a name without a composite takes the sector's equal share before caps. A name over the stock cap is held at it and the excess spread over the rest of its sector; the sector cap applies to the run's sector weight. What a sector cannot place is unallocated with its reason and never moves to another sector, since the sector weights are the run's decision; a sector the screen can shortlist no name in already has no weight in concentrated mode, so only caps, a sector with no chosen candidate or benchmark tilt leave cash. Weights are shown to 2 places by largest remainder within each sector, so the rows and Unallocated sum to exactly 100.00. The large, mid and small cap mix is shown beside an optional target mix with the gap, never enforced. The drift comparison and "review the thesis" wait for holdings (main plan items 10 and 11).

## Cadence

| Step | When |
|---|---|
| Structured macro series | On each release (jobs as in the main plan) |
| New macro documents | When they appear, through RSS or upload; extraction runs on arrival |
| Sector scoring (L3) | Monthly, on the first weekend; also after each RBI policy meeting and the Budget |
| Universe screen (L5) | Quarterly, after results season (mid-Feb, mid-May, mid-Aug, mid-Nov), and whenever the selected sectors change |
| Nifty 500 list and AMFI cap list | Nifty 500 after each March and September reconstitution; AMFI list each January and July |
| Deep research (L6) | Whenever Kushagra uploads reports; the quarterly thesis re-check is a rule |

Each run is a `research_run` row. The Research screen can compare any two runs ("what changed since last month and why").

## Checking that it works

- **Backtest of the sector model.** Factors 3–7 depend only on prices and fundamentals, so they can be rebuilt for past dates. Every month, check whether the top third of sectors by composite beat the bottom third over the next 3 and 6 months, along with the hit rate and the spread. Factors 1 and 2 (themes and activity) can only be judged going forward, from the stored runs.

  **Built (20 Nov 2026).** `alphapulse backtest sectors`, and a monthly job after the research run, reads factors 3 to 6 at the last Nifty 500 session of every past month with today's members in their current sectors, units from today's AMFI list and each year's statement counted 2 months after it ended, and scores them by the research run's rules and weights. A factor weighted 0 is not read, so valuation is left out by default, and a factor with no Z in a month is left out of that month's composites. Months run from the first in which relative strength and breadth both score to the last with 3 months of sessions after it. Forward returns are each sector's own index over the next 3 and 6 months. Each third is the whole part of a third of the sectors with a composite and a return, ties in funnel order, and a month with fewer than 5 such sectors is not tested. The Backtest card on the Sectors screen shows the hit rate, the mean and median spread and the top third against the Nifty 500 for each window and each year, the spread by month with its running total, and the biases in words: survivorship, today's AMFI list, the assumed reporting lag, no costs and overlapping windows. On the data of 20 Nov 2026 it covers Jan 2004 to Jul 2026, and earnings momentum weighs only from May 2023. Factors 1 and 2 are judged going forward from stored runs on Research → Journal.
- **Honesty about limits.** About 25 sectors and a few years of monthly data is a small sample. The screen shows the sample size and a warning, as rule proposals already do.
- **Survivorship bias.** The current Nifty 500 list was not the list in past years. The backtest is labelled biased until enough dated lists have built up; historical lists are uploaded if official ones can be found.
- **Journal.** Each candidate and its thesis is recorded with prices 3, 6 and 12 months later, so the funnel's own picks can be measured.

  **Built (20 Nov 2026).** The journal is read from the audit log when shown, with no table of its own: each Start research and each move into candidate, watchlist or rejected is an entry with its day, the thesis as it stood then (replayed from the thesis writes) and the reject reason. Each entry's return runs from the close on its day to the close 3, 6 and 12 months later (the session on or before each, at most 7 days before), against the Nifty 500 and the name's sector index, and a horizon not reached says when it is due. The summary gives, for candidate or watchlist, rejected, and researched but undecided, the entries matured, the mean and median excess over the Nifty 500 and the share that beat it, with a warning under 20 matured. Every stored research run is also judged going forward: its own composites ranked into thirds by the backtest's rule, each sector's index over the 3 and 6 months after the run, and the spread, so factors 1 and 2 are judged as runs age; the summary waits for 12 matured runs. Research → Journal shows both. On the data of 20 Nov 2026 no run has matured; the first is due on 20 Feb 2027.

## Data model additions

| Group | Tables | Notes |
|---|---|---|
| Sources | `source_document`, `document_parse`, `document_page` | Publisher, title and an optional day as supplied, content hash, link to `raw_artifact`; each parse's parser identity; every physical page's text by parse |
| Macro | `macro_series`, `macro_observation` | Period and release date kept separately |
| Themes | `theme`, `theme_evidence`, `theme_sector_exposure`, `extraction_proposal` | Proposal status: proposed, accepted, edited, rejected, auto-rejected (quote not found) |
| Taxonomy | `sector`, `instrument_sector`, `sector_activity_series` | Editable mappings with history |
| Scoring | `research_run`, `sector_factor_value`, `sector_score` | Raw value, Z-score, weight and contribution per factor; stage; composite |
| Metrics | `sector_metric_def` (loaded from YAML), `company_metric_value` | Source: computed, extracted or verified; as-of date |
| Screen | `index_membership`, `cap_list`, `cap_list_entry`, `cap_list_capture`, `screen_result` | Point-in-time membership; AMFI lists by period and capture, read by ISIN at a moment in place of a `cap_bucket` table (see L5); the step where each name dropped out and why |
| Research | `research_report`, `report_figure`, `thesis`, `candidate` | Candidate states: screened, researching, candidate, watchlist, rejected |
| Portfolio | `target_allocation` | Sector and stock targets per run |

## AI extraction step

- **One port, `extractor`,** with a fixed JSON schema per document type (macro, research report, company document). Prompts live in the repo and are versioned. Each output records the prompt version and model used.
- **Model provider: OpenAI** (Kushagra, 19 Nov 2026). OpenAI is the only AI provider anywhere in AlphaPulse. The port has one adapter, OpenAI's API, called by the worker with a key read from a file outside the repo. The R0 trial picks the model and records it with each output.
- **Cost control:** extraction runs once per document (keyed by hash). The monthly spending cap is **US$10** (Kushagra, 19 Nov 2026), editable in Settings. Once a month's spend reaches it, extraction stops until the next month. Spend and the cap are shown on the System screen.
- **Built (19 Nov 2026).** `alphapulse/extraction/` sends a marked document once per parse, prompt and model, under the cap, and stores each proposal with its checked quotes and sectors. Research → Review accepts it into a theme, adds it to one, or rejects it. Costs count from the answer's token usage at published rates plus 10%, or at the full reservation when no usage came back.
- **Privacy:** only public documents go to OpenAI, such as IMF, World Bank, RBI and Government of India releases (Kushagra, 19 Nov 2026). Each document carries a flag saying whether it may be sent. Broker and other research reports whose terms call them confidential are refused for extraction and stay local. Holdings and personal data are never sent in extraction calls.

## Screens

| Screen | Contents |
|---|---|
| Research → Macro | Global and India series with charts; active themes with strength, evidence and review-by date |
| Research → Review queue | Proposed themes, exposure rows and extracted figures, each beside its source page; accept, edit or reject |
| Research → Sectors | Scoreboard (factor Z-scores, composite, 1- and 3-month change, stage, weight); the rotation chart; sector detail drawer |
| Research → Screen | Funnel counts at each step, the shortlist, and the reason each name dropped out |
| Research → Candidates | Board: screened → researching → candidate → watchlist or rejected |
| Research → Sources | Library of uploaded documents with each physical page's text, and a quote check on the page shown; fetched documents and extraction status come later |
| Dossier → Research tab | Consensus, peer view, valuation, red flags, thesis |
| Settings → Research | Factor weights, λ, N, caps, liquidity floor, quality gates, extraction budget |

## Build order

**The funnel comes first** (Kushagra, 17 Nov 2026). Steps that need Upstox data (sector indices, liquidity, fundamentals) pull in the main plan's Upstox wrappers, daily bars and fundamentals (steps 13, 15 and 23) as they are reached. The rest of the dashboard follows.

**Phase R0: spikes.** Each ends in a short findings note.

1. Upstox fundamentals for all Nifty 500 names: coverage, history depth (how many years), and any industry code.
2. Official files: Nifty 500 list (fields, terms for automated download), AMFI cap list format, NSDL FPI sector file terms.
3. APIs: World Bank, IMF DataMapper, FRED, RBI DBIE, MOSPI. For each: what is reachable, the formats, and release dates.
4. PDF parsing on one RBI policy statement, one IMF WEO chapter, the Budget at a glance and one broker report.
5. Extraction trial on the same four documents: quote-check pass rate, schema validity, cost per document.

**Phase R1: universe and taxonomy.** Nifty 500 and AMFI ingest, sector mapping table, sector indices from constituent bars, liquidity.

**Phase R2: macro series.** Series ingest for the sources above, with release dates; Macro screen.

**Phase R3: documents and extraction.** Source library, page store, extractor port, quote check, review queue.

**Phase R4: themes.** Theme lifecycle, exposure matrix, macro tailwind factor.

**Phase R5: sector scoring.** All 7 factors, robust Z-scores, composite, stage, weights, Sectors screen, run comparison.

**Phase R6: metrics and screen.** YAML metric sets (start with 8 sectors), Tier A metrics, quality gates, Screen screen.

**Phase R7: deep research.** Research report extraction, Dossier research tab, thesis, candidate board, link into the watchlist and rule proposals.

**Phase R8: portfolio and checking.** Portfolio proposal, drift link, sector-model backtest, candidate journal.

## Decisions

Answered by Kushagra on 17 Nov 2026, or defaults he has seen and not changed. Each can still change without a redesign.

| Question | Decision |
|---|---|
| Real money or research? Horizon? | Real long-term book, 1–3 year horizon (default) |
| What do Z-scores do? | Both: rank sectors for research **and** set sector weights (concentrated mode) (default) |
| Market-cap filter | Large and mid caps pass; small caps through a stricter gate (₹25 crore liquidity, top-ranked or early sectors only). ₹10 crore liquidity floor otherwise. **Decided.** |
| Sector metrics | Rank companies within a sector; several metrics per sector (default) |
| First detailed metric sets | Banks, NBFCs, IT services, pharma, capital goods, cement, autos and FMCG. **Decided.** |
| Final output | Shortlist with theses, plus suggested weights; Nifty 500 as benchmark; caps of 8% per stock and 30% per sector (default) |
| Cadence and sources | Sectors monthly, companies quarterly; free official sources plus reports Kushagra downloads (default) |
| AI model for extraction | OpenAI's paid API, automatic, and the only AI provider in the app. US$10 a month cap, in Settings and shown on the System screen. Public documents only; confidential broker reports are not sent. The R0 trial picks the model. **Decided** (19 Nov 2026). |
| Priority against the dashboard | The research funnel first; Upstox pieces are built when a funnel step needs them. **Decided.** |
| FRED | Kushagra's free API key is stored on the VPS outside the repo. **Done.** |
