
import {
  Page,
  Section,
  Text,
  Table,
  Callout,
  TableOfContents,
  Steps,
  NumberedList,
  BulletList,
  LinkCards,
  Divider,
  BackToTop,
  Diagram,
  useGrokTheme,
} from "grok/canvas";

function CodeBlock({ code }: { code: string }) {
  const theme = useGrokTheme();
  return (
    <pre
      style={{
        fontFamily: theme.font.mono,
        fontSize: theme.font.code.fontSize,
        lineHeight: theme.font.code.lineHeight,
        background: theme.bg.subtle,
        color: theme.text.primary,
        padding: 12,
        overflowX: "auto",
        whiteSpace: "pre-wrap",
        borderRadius: theme.radius.md,
      }}
    >
      {code}
    </pre>
  );
}

export default function IndiaInvestmentDashboardSpec() {
  return (
    <Page
      title="India personal investment dashboard: research briefing and build spec"
      summary="A useful personal dashboard can assemble fundamentals, fund metrics, tax lots, news, and configurable rule-based alerts so you decide when to act. It cannot reliably tell you the exact stock or fund to buy, the exact price, or the exact time to sell. Build a research and risk cockpit, keep short-term timing tools separate from long-term SIP and valuation views, and treat every signal as a user-editable heuristic — not a guaranteed call."
      width="wide"
    >
      <Text>
        Compiled 13 November 2026, Asia/Calcutta (IST), for Kushagra Mathur. This is a sourced briefing to hand to an engineering team — not investment advice, and not a buy or sell call on any security or scheme. Tax rates and API prices can change; re-check official pages before coding them into production.
      </Text>

      <Callout tone="warning" lead="Regulatory framing">
        Under the SEBI (Investment Advisers) Regulations, 2013, “investment advice” is advice on investing in, purchasing, selling or otherwise dealing in securities, including portfolio advice, given for the benefit of a client. An “investment adviser” is a person who, for consideration, is engaged in the business of providing such advice. Advice widely available through newspapers, magazines, or electronic or broadcasting media is excluded; a later proviso also says trading calls are not investment advice for these regulations. A private tool you run for yourself is not, by itself, an advisory business. If the same product is later sold, subscribed, or used to issue personalised buy/sell calls, SEBI IA and/or Research Analyst registration can be engaged. Official IA text last amended 16 December 2024 in the PDF reviewed; a 25 November 2025 RA consolidation also exists on SEBI’s site. Design the product to surface signals and disclaimers, never guaranteed calls. Sources: https://www.sebi.gov.in/sebi_data/attachdocs/feb-2025/1740726382475.pdf and https://www.sebi.gov.in/legal/regulations/nov-2025/securities-and-exchange-board-of-india-research-analysts-regulations-2014-last-amended-on-november-25-2025-_98248.html
      </Callout>

      <TableOfContents
        title="Contents"
        items={[
          { label: "Stock fundamentals catalogue", id: "fundamentals" },
          { label: "Buy/sell signal rules engine", id: "rules" },
          { label: "Mutual fund selection and timing", id: "funds" },
          { label: "Macro, news and sentiment", id: "macro" },
          { label: "Tax-aware sell logic", id: "tax" },
          { label: "Groww Trade API deep dive", id: "groww" },
          { label: "Other real-time data routes", id: "realtime" },
          { label: "Recommended real-time architecture", id: "architecture" },
          { label: "Data sources and APIs", id: "sources-apis" },
          { label: "Engineering spec", id: "spec" },
          { label: "What Reddit, HN and X say", id: "social" },
          { label: "Where I would push back", id: "pushback" },
          { label: "Open questions and risks", id: "risks" },
          { label: "Source list", id: "sourcelist" },
        ]}
      />

      <Section heading="1. Stock fundamentals catalogue" id="fundamentals">
        <Text>
          Ratios are almost mute in isolation. Zerodha Varsity’s fundamental-analysis module stresses comparing a company with peers of similar size and with its own history, and adjusting for differing accounting policies. There is no official SEBI “correct” threshold set. Varsity also says there is no prescribed universal checklist — each investor should build one on sound logic. The numbers below are rules of thumb from named educational sources, not laws of investing.
        </Text>
        <Text>
          Primary walkthroughs: Varsity Financial Ratio Analysis Part 1 (https://zerodha.com/varsity/chapter/financial-ratio-analysis/), Investment Due Diligence (https://zerodha.com/varsity/chapter/investment-due-diligence/), and Financial Ratios Part 3 (https://zerodha.com/varsity/chapter/financial-ratios-part-3/).
        </Text>
        <Table
          columns={["Metric", "What it tells you", "Rule of thumb (sourced; not a law)", "Typical data source"]}
          rows={[
            [
              "P/E",
              "How much the market pays for a unit of earnings. Varsity treats this as a valuation ratio to compare with peers and history, not as a standalone cheap/expensive stamp.",
              "No universal cutoff in Varsity. High P/E can be justified by growth or punished later. Compare sector and own history.",
              "Company filings (NSE/BSE, annual report); a licensed fundamentals vendor or broker fundamentals API. Do not scrape Screener or Tickertape (see ToS below).",
            ],
            [
              "PEG (P/E / expected earnings growth)",
              "Attempts to scale valuation by growth (GARP-style).",
              { text: "Unverified this turn. Popular ‘PEG below 1’ write-ups could not be opened (Investopedia returned HTTP 402). Do not hard-code a cutoff without a source you can cite.", tone: "warning" },
              "Same as P/E, plus a documented growth estimate. Flag the growth source in the UI.",
            ],
            [
              "P/B",
              "Price versus accounting equity. Varsity notes P/B is often more relevant for capital-intensive and financial firms, and should be read with other ratios.",
              "No single cutoff in the Varsity chapter. Use peer and history comparison, especially for banks and NBFCs.",
              "Balance sheet plus share count; same licensed path.",
            ],
            [
              "P/S",
              "Useful when earnings are cyclically depressed or distorted by write-offs, per Varsity.",
              "Compare with peers; no official cutoff.",
              "P&L revenue plus share count.",
            ],
            [
              "ROE",
              "Profitability on shareholders’ equity. High ROE with high debt can be misleading — Varsity repeatedly ties ROE to leverage.",
              "Varsity’s illustrative 10-point checklist uses ROE > 25%, ‘higher the better,’ but only if debt is checked. In comments, the same author has also called debt-to-equity ‘something like 0.5 or lower’ desirable when reading high ROE. This is one educator’s starting checklist, not a market standard.",
              "P&L plus equity; watch standalone versus consolidated.",
            ],
            [
              "ROCE / ROA",
              "Return on capital employed or assets — how efficiently the whole capital base earns.",
              "No official cutoff found in the chapters opened this turn. Compare peers and trend. Banks and NBFCs need a different ratio set (Varsity flags this gap).",
              "Same filings.",
            ],
            [
              "Gross / PAT margins",
              "Evidence of pricing power or a moat (gross margin) and of profit conversion (PAT).",
              "Checklist: gross profit margin > 20% as a starting heuristic; revenue growth in line with gross profit growth.",
              "P&L, multi-year.",
            ],
            [
              "EPS consistency",
              "Earnings per share should be consistent with net profit; share dilution can hurt holders.",
              "Checklist: EPS consistent with net profits. Track share count, not just PAT.",
              "P&L plus diluted shares.",
            ],
            [
              "Revenue and profit CAGR",
              "Whether growth is durable, not a one-year spike.",
              "No official CAGR cutoff in the opened Varsity checklist. Prefer multi-year series and peer context.",
              "Annual and quarterly statements.",
            ],
            [
              "Free cash flow / CFO",
              "Cash generated from operations. Accrual profits without cash are a warning.",
              "Checklist: cash flow from operations has to be positive. Growing sales backed only by receivables is ‘not a great sign.’",
              "Cash-flow statement plus receivables days.",
            ],
            [
              "Debt / equity",
              "How much of the business sits on borrowed money; finance cost can eat earnings.",
              "Checklist: the company should not be highly leveraged. Author comment: D/E something like 0.5 or lower is desirable when paired with high ROE. Banks are different.",
              "Balance sheet.",
            ],
            [
              "Interest coverage",
              "EBIT or operating profit versus finance cost — ability to service debt.",
              { text: "Varsity mentions checking interest coverage when capex is debt-funded; no numeric cutoff was stated in the pages opened. Leave the threshold user-configurable and sector-aware.", tone: "warning" },
              "P&L finance cost plus EBIT.",
            ],
            [
              "Inventory and receivables",
              "Working-capital quality for manufacturers.",
              "Checklist: growing inventory plus growing PAT margin can be healthy; always check inventory days. Sales backed by receivables is a caution.",
              "Balance sheet plus notes.",
            ],
            [
              "Dividend yield",
              "Cash returned versus price. High yield can mean cheapness or a shrinking business.",
              "No official buy cutoff. Show yield, payout, and whether FCF covers the dividend.",
              "Corporate actions plus price.",
            ],
            [
              "Promoter holding and pledge",
              "Alignment and financing stress. Rising pledge is often treated as a governance red flag in Indian practice, but I did not open a SEBI numeric danger threshold this turn.",
              { text: "Show the series and large changes; do not hard-code an unofficial cutoff unless you source it.", tone: "warning" },
              "Shareholding pattern filings (exchange / depository disclosures).",
            ],
            [
              "FII / DII holding changes",
              "Who is adding or exiting, at stock and market level. Flows are context, not a forecast.",
              "No official timing rule. Surface period-on-period changes and avoid treating one week of FII selling as a sell signal.",
              "Shareholding patterns; market-level FPI/DII reports (NSDL/NSE).",
            ],
            [
              "Business simplicity / subsidiaries",
              "Governance and understandability.",
              "Checklist starting point: 1–2 simple business lines; not many subsidiaries. Subjective — keep as a qualitative flag, not a score that auto-rejects conglomerates.",
              "Annual report segment note.",
            ],
          ]}
        />
        <Text>
          Varsity explicitly says a company can pass every checklist item and still be a poor buy if the price is wrong; the next step it teaches is valuation, with DCF as the most popular formal method — not a moving-average cross.
        </Text>
      </Section>

      <Section heading="2. Buy/sell signal rules engine — short-term vs long-term" id="rules">
        <Text>
          Implement this as a rules engine with user-editable parameters, not as an oracle. Leading indicators (RSI and other oscillators) give false signals; lagging indicators (moving averages) signal after the move. Varsity is explicit that in a prolonged uptrend RSI can stay “overbought” for a long time, and blindly shorting is a mistake.
        </Text>
        <Text>
          Short-term book (days to a few weeks):
        </Text>
        <Table
          columns={["Rule family", "What the source actually says", "How to implement as an alert"]}
          rows={[
            [
              "EMA / SMA crossovers",
              "Varsity’s authored crossover examples: 9×21 EMA for short-term (a few sessions); 25×50 EMA for medium-term (up to a few weeks); 50×100 EMA for trades lasting up to a few months; 100×200 EMA for longer investment-style holds (some over a year). It also warns that in non-trending markets, moving averages produce whipsaws and frequent losses.",
              "Alert when the shorter EMA crosses the longer EMA on the chosen timeframe, after the bar closes. Default off for the long-term portfolio view. Do not auto-place orders.",
            ],
            [
              "Single 50-day EMA system (example, not a recommendation)",
              "Varsity example: go long when price moves above the 50-day EMA; exit when it moves back below. This is a teaching system, not a proven edge.",
              "Optional preset, clearly labelled ‘example system from Varsity,’ with a whipsaw warning.",
            ],
            [
              "RSI (Wilder; default 14-period)",
              "Oscillates 0–100. Varsity: 30 to 0 is treated as oversold (possible upward correction); 70 to 100 as overbought (possible downward correction). Useful mainly at extremes. If RSI stays pinned in the overbought zone in a strong uptrend, look for buys rather than shorts; the reverse in a grind-down. Confirm with price pattern, volume, and support/resistance.",
              "Configurable bands (default 30/70). Alert on a cross of the band after a prolonged stay, not on every tick in a trend. Never as a standalone order trigger.",
            ],
            [
              "MACD (Appel; 12/26 EMA, signal line)",
              "Varsity Indicators Part 2: MACD line = 12-day EMA minus 26-day EMA. A cross of the centerline from negative to positive is taught as rising bullish momentum; the reverse as rising bearish momentum. Traders also watch signal-line crosses (read the chapter for the full teaching system).",
              "Centerline and signal-line crossovers as optional alerts, daily or hourly, with a lagging-plus-false-signal disclaimer.",
            ],
            [
              "Volume, support/resistance, 52-week high/low",
              "Volume should confirm breakouts (Varsity volume chapter, referenced from the TA module). 52-week highs and lows are useful context and appear in Groww’s quote payload (week_52_high / week_52_low). They are not, by themselves, buy or sell instructions.",
              "Show distance from the 52-week range; optional alert on new highs/lows or on a volume spike versus a user-set average. Support/resistance should be user-drawn or computed with a disclosed method.",
            ],
            [
              "Stops, trailing stops, position size",
              "Risk controls belong in the engine. I could not open Investopedia’s 2% rule or ATR-stop pages this turn (HTTP 402), so I am not inventing a 2% or ‘2× ATR’ default as a sourced law. ATR itself is Wilder’s volatility measure and is widely used for stop distance; treat any multiplier as user-configurable.",
              "Require a stop to be set before a short-term setup is marked active. Position size = (capital × user risk %) / (entry − stop). Trail only if the user opts in. Preview charges, STT and tax before a sell.",
            ],
          ]}
        />
        <Text>
          Sources: Varsity Moving Averages (https://zerodha.com/varsity/chapter/moving-averages/), Indicators Part 1 / RSI (https://zerodha.com/varsity/chapter/indicators-part-1/), Indicators Part 2 / MACD (https://zerodha.com/varsity/chapter/indicators-part-2/). The popular “50/200 DMA golden cross” is widely used in market slang; Varsity’s own long-horizon pair in the chapter is 100×200 EMA. Offer 50×200 as an optional preset, and say so.
        </Text>
        <Text>
          Long-term book (years; equity and equity funds): primary filters are quality and valuation, plus a written thesis and a re-check cadence (quarterly results, annual report, promoter/FII changes). Do not drive long-term entries off 5-minute RSI or live LTP. End-of-day prices are enough for valuation bands and SIP dates. Optional valuation-band alerts — for example P/E versus its 5-year median, or P/B versus the sector median, crossed a user threshold — are screens, not intrinsic value. Exit rules that belong here: thesis broken (debt spike, pledged shares jump, CFO turns negative, governance event), a position-size cap, or a planned rebalance — not a MACD cross. Tax and exit-load previews belong on every sell.
        </Text>
      </Section>

      <Section heading="3. Mutual fund selection and timing" id="funds">
        <Table
          columns={["Metric / concept", "What it tells you", "Implementation note"]}
          rows={[
            [
              "Direct vs regular plan",
              "Same scheme, same portfolio, same manager. Direct plans exclude distributor commission and therefore have a lower expense ratio and a separate, usually higher, NAV. SEBI required this structure from 1 January 2013 (recalled in SEBI’s 5 November 2024 circular).",
              "Default the dashboard to direct plans. Always show plan type beside any return.",
            ],
            [
              "Base expense ratio / TER",
              "Cost drag. AMFI publishes scheme TERs; its TER page (reviewed 13 November 2026, IST) describes Base Expense Ratio under the SEBI (Mutual Funds) Regulations, 2026, plus brokerage, transaction cost and statutory levies including GST. Direct-plan base expenses exclude distribution commission.",
              "Ingest AMFI TER spreadsheets. Compare a scheme with its category median. Flag the 2026 regulation-year labelling in the data model so a future rename does not silently break parsers.",
            ],
            [
              "CAGR, rolling returns, XIRR",
              "CAGR is point-to-point and can be gamed by start and end dates. Rolling returns show consistency. XIRR is the right personal return once SIPs and redemptions exist.",
              "Show 1y/3y/5y/10y plus rolling windows; compute XIRR on the user’s actual cash flows. Never rank funds on a single trailing CAGR.",
            ],
            [
              "Alpha, beta, Sharpe, Sortino, standard deviation",
              "Risk-adjusted performance versus a stated benchmark and risk-free rate. Useless if the benchmark is wrong or the window is too short.",
              "Disclose benchmark, window, and risk-free rate. Prefer official factsheets, AMFI, or registrar data over scraped app pages.",
            ],
            [
              "AUM, manager tenure, portfolio overlap",
              "Capacity, continuity, and hidden concentration if several ‘diversified’ funds own the same stocks.",
              "Show AUM trend and manager start date from factsheets. Overlap needs portfolio holdings (monthly or quarterly). Warn if overlap data is stale.",
            ],
            [
              "Exit load",
              "A time-based fee on early redemption; can dominate a short hold.",
              "Store the load schedule per scheme and apply it in the sell preview.",
            ],
            [
              "Category (horizon)",
              "AMFI/SEBI categories: liquid, ultra-short, arbitrage and similar for short-term cash parking; index, flexi-cap, ELSS and other equity categories for long-term goals. ELSS has a statutory 3-year lock-in — confirm lock-in from the scheme document, not from memory in code.",
              "Tag each scheme with SEBI category and a user goal (emergency, short, long, tax-saving). Do not default to short-term equity.",
            ],
            [
              "SIP vs lumpsum vs STP",
              "AMFI’s investor booklet: SIP invests a fixed amount at regular intervals (rupee-cost averaging, behavioural discipline, no profit guarantee). Lumpsum deploys immediately and suits surplus funds plus a long horizon and the willingness to sit through drawdowns. STP systematically moves money, usually from a debt scheme into equity, to reduce timing risk while staying invested in a product.",
              "For salary cash-flows, default the UX to SIP. For a windfall, offer an STP plan with a user-chosen window rather than a ‘wait for the crash’ cash pile. See the WhiteOak/Outlook evidence in the pushback section.",
            ],
          ]}
        />
        <Text>
          Sources: SEBI circular 5 November 2024 (https://www.sebi.gov.in/sebi_data/attachdocs/nov-2024/1730809272616.pdf); AMFI TER of MF schemes (https://www.amfiindia.com/ter-of-mf-schemes); AMFI investor booklet (https://www.amfiindia.com/uploads/AMFI_Understanding_Mutual_Funds_IAP_Booklet_Final_Website_version_860a5b77aa.pdf).
        </Text>
        <Callout tone="warning" lead="Groww Trade API does not replace a mutual-fund data stack">
          Official instrument docs describe CASH (equity and indices) and FNO only. Holdings are equity delivery stocks in the demat account. Historical and backtesting APIs are documented for CASH and FNO, with equity, index and FNO history from 2020 on the backtesting page. I found no mutual-fund NAV, holdings, or SIP endpoints in the Trade API pages opened this turn. Use AMFI (and optionally mfapi.in, with caveats) for NAVs, plus CAS or statement import for the user’s fund lots.
        </Callout>
      </Section>

      <Section heading="4. Macro, news and sentiment panel" id="macro">
        <Table
          columns={["Feed", "Why it belongs", "Source to prefer", "Refresh"]}
          rows={[
            [
              "Nifty 50 / Sensex P/E, P/B, dividend yield",
              "Market-level valuation context for ‘is the index rich versus its own history?’ — not a timing trigger on its own.",
              "Official NSE Indices historical reports (P/E, P/B and Div.Yield values) at https://www.niftyindices.com/reports. Do not scrape the NSE quote site.",
              "Daily, after close",
            ],
            [
              "India VIX",
              "Implied near-term volatility of Nifty options. High VIX is stress, not an automatic buy-the-dip.",
              "NSE India VIX reports: https://www.nse.in/reports-indices-historical-vix (confirm the live product page; do not scrape).",
              "Intraday only if you have a licensed live feed; otherwise end of day",
            ],
            [
              "RBI repo / policy",
              "Rates, liquidity and the policy stance, which feed into debt-fund and bank-stock context.",
              "RBI monetary policy press releases and the policy statement on rbi.org.in.",
              "On meeting days; cache the current repo rate",
            ],
            [
              "Inflation (CPI / WPI)",
              "Real-return and policy context.",
              "MOSPI press releases; RBI references. Use the official series, not a news paraphrase, for the stored number.",
              "On release",
            ],
            [
              "FII / DII (FPI) flows",
              "Daily and monthly positioning at market level.",
              "NSDL FPI Monitor and/or NSE FII-DII reports, under their terms. Not scraped unofficial mirrors.",
              "Daily after publication",
            ],
            [
              "Earnings calendar and corporate actions",
              "Results, dividends, splits, bonuses, buybacks — needed both for alerts and for lot adjustments.",
              "Exchange corporate announcements (licensed or official download), company filings, depository corporates. Groww holdings fields already include corporate_action_additional_quantity, which is useful but not a complete corporate-actions feed.",
              "Intraday poll of official announcement feeds if licensed; else several times a day",
            ],
            [
              "News and sentiment",
              "Context around a name or the market. Sentiment scores are noisy and easy to overfit.",
              "Licensed news APIs, or official RSS from SEBI, RBI, PIB, and reputable publishers under their terms. Do not scrape Moneycontrol or ET HTML. If you add a sentiment score, show the underlying headlines and date it.",
              "15–60 minute poll, or a vendor firehose",
            ],
          ]}
        />
      </Section>

      <Section heading="5. Tax-aware sell logic" id="tax">
        <Text>
          Verified against the Income Tax Department’s capital-gains explainer on 13 November 2026, IST, and cross-checked with AMFI’s mutual-fund tax note and an AMC tax reckoner for FY 2026-27. The Income-tax Act, 2025 is in force from 1 April 2026 (PIB, 3 September 2025). PIB said the rewrite was not meant to change tax rates. The ITD page still explains equity rates with the familiar section 111A / 112A language. An ICICI Prudential Tax Reckoner labelled “FY 2026-27, as per Finance Act, 2026” uses the same headline rates and cites section 76(5)(b) of the 2025 Act for specified mutual funds. Engineers should treat section numbers as recodified and re-read the Act plus the latest Finance Act before hard-coding section IDs; the rates below are what the official ITD page stated on the research date.
        </Text>
        <Table
          columns={["Asset", "Holding period for long-term", "Tax treatment (plus surcharge and 4% health and education cess, where applicable)"]}
          rows={[
            [
              "Listed equity shares, equity-oriented mutual funds, units of business trusts, with STT paid as required",
              "More than 12 months",
              "STCG (section 111A on the ITD page): 20% if transferred on or after 23 July 2024 (15% if transferred before that date). LTCG (section 112A): 12.5% on gains above ₹1,25,000 in a year if transferred on or after 23 July 2024 (10% if transferred before). The ₹1.25 lakh exemption is aggregate, once per year, for these 112A gains. No indexation. Chapter VI-A deductions are not allowed against this income. Resident individuals and HUFs may adjust the basic exemption limit in the limited way the page describes. ITD also states that rebate under section 87A is not available for LTCG taxed under 112A.",
            ],
            [
              "Specified / debt-oriented mutual funds (more than 65% in debt and money-market instruments, or a fund of such funds), acquired on or after 1 April 2023",
              "Not applicable — gains are deemed short-term",
              "Taxed at the investor’s slab rate, regardless of holding period (ITD/AMFI/section 50AA framework; AMFI notes the definition tightened from FY 2025-26 so that only debt-oriented schemes and their FoFs sit in this bucket). No indexation.",
            ],
            [
              "Specified / debt-oriented funds acquired before 1 April 2023",
              "AMFI/AMC reckoners: more than 12 months if listed, 24 months if unlisted (for transfers on or after 23 July 2024)",
              "LTCG at 12.5% without indexation in the reckoners reviewed; STCG at slab rates. Confirm lot-level treatment with a tax adviser — this is an AMC/AMFI reading of the pre-2023 book, not a substitute for the Act.",
            ],
            [
              "Other mutual funds that are neither equity-oriented nor ‘specified’ (some hybrids, gold, certain FoFs)",
              "AMFI: more than 12 months (listed) or 24 months (unlisted) for transfers on or after 23 July 2024 (36 months if transferred before that date)",
              "LTCG generally 12.5% without indexation (ITD general LTCG rule from 23 July 2024); STCG at slab rates in the AMC tables. Classification depends on actual equity/debt weights — do not guess from the marketing name.",
            ],
          ]}
        />
        <Text>
          Sources: ITD Capital Gain page, opened 13 November 2026, IST (https://www.incometaxindia.gov.in/w/capital-gain); AMFI tax regime note (https://www.amfiindia.com/investor/knowledge-center-info?zoneName=TaxRegimeForMutualFunds) — the page is still headed FY 2024-25 but includes the Finance (No. 2) Act 2024 definition change from FY 2025-26, so treat it as partly stale; ICICI Prudential Tax Reckoner 2026-27 (https://www.icicipruamc.com/blob/knowledgecentre/tax_reckoner/Tax%20Reckoner%202026-27.pdf), an AMC document, not the Act; PIB on the Income-tax Act, 2025, posted 3 September 2025, 10:07 AM as printed (https://www.pib.gov.in/PressNoteDetails.aspx?ModuleId=3&NoteId=155137&lang=2&reg=3).
        </Text>
        <Text>What the sell module should do:</Text>
        <BulletList
          items={[
            "Store every lot: scheme or ISIN, quantity, acquisition date and cost, STT flag, plan type, and whether it is a specified/debt or equity-oriented fund (from official classification, updated).",
            "On a proposed sell, preview which lots (FIFO or a user method), days to long-term status, STCG versus LTCG, the remaining 112A exemption, exit load, and estimated tax at current rates — plus a reminder that surcharge, cess and the user’s slab (for debt) matter.",
            "Optional harvest/wait alert: you are 12 days short of 12-month LTCG; estimated tax difference is Rs X. Never auto-delay or auto-sell. Opportunity cost can exceed the tax saved.",
            "Do not invent a tax-loss-harvesting strategy as default advice; offer a calculator only.",
          ]}
        />
      </Section>

      <Section heading="6. Groww Trade API deep dive" id="groww">
        <Text>
          Pages opened 13 November 2026, IST: Python SDK intro (https://groww.in/trade-api/docs/python-sdk), cURL intro (https://groww.in/trade-api/docs/curl), live data, feed/WebSocket, instruments, historical data, backtesting, portfolio, changelog, and the official blog “API Trading on Groww” dated 30 September 2026 (https://groww.in/blog/api-trading-on-groww). Symbol names in official snippets below are documentation examples, not recommendations.
        </Text>

        <Text>Access and pricing</Text>
        <BulletList
          items={[
            "Requires a Groww account and an active Trading API subscription (SDK and cURL intros).",
            "Blog (30 September 2026): Free trial, Rs 0/month — Groww Cloud and all APIs except Live Data and Backtesting. You can authenticate, fetch instruments, place, modify and cancel orders, create smart orders, and read positions, holdings and margin. You cannot use live quotes, LTP, OHLC, option chain and Greeks, or historical candle data used for backtesting.",
            "Monthly: Rs 499 per month plus taxes, described as billed at Rs 6,000 per year. Yearly: Rs 417 per month plus taxes, billed at Rs 4,999 per year. Auto-renew; amount deducted from Groww balance. Review screen shows 18% tax. The difference between free and paid is data access, not order placement.",
            "Python 3.9+; pip install growwapi and, for TOTP, pip install pyotp.",
          ]}
        />

        <Callout tone="warning" lead="Asset coverage — official docs disagree">
          The Python SDK intro says Groww Trading APIs support equity (CASH) and derivatives (FNO) and that you can trade across NSE, BSE, and MCX exchanges. Key features also list multi-asset trading including MCX. The cURL intro says, as an important note, that the APIs currently support equity (CASH) and derivatives (FNO) trading only, and that commodities trading (MCX segment) is not available at this time. A Reddit user in August 2026 reported that placing a commodity order returned GA001, “Orders are currently not supported for commodity segment,” despite order docs mentioning commodity. Treat MCX as unsupported until Groww’s docs are consistent and a live test in a paper or small order confirms otherwise.
        </Callout>

        <Text>
          Authentication: three flows, and a real inconsistency on TOTP. All subsequent REST calls use headers Authorization: Bearer ACCESS_TOKEN, Accept: application/json, and X-API-VERSION: 1.0.
        </Text>
        <Table
          columns={["Flow", "How it works (as documented)", "Lifetime / friction"]}
          rows={[
            [
              "1. UI access token",
              "cURL docs: Groww profile, then settings, then Trading APIs, then Generate API keys, then Access Token. Use the token directly as the Bearer token.",
              "Expires daily at 6:00 AM (timezone not stated on the page; almost certainly IST, but confirm). Manual regeneration.",
            ],
            [
              "2. API key + secret (approval)",
              "Create a key on the Groww Cloud API Keys page. Exchange it at POST https://api.groww.in/v1/token/api/access with Authorization: Bearer USER_API_KEY and body key_type approval, a SHA-256 checksum of secret + timestamp, and timestamp in epoch seconds (valid 10 minutes; send the same value in the body). SDK helper: GrowwAPI.get_access_token(api_key=..., secret=...).",
              "Both Python and cURL pages say this requires daily approval on the Groww Cloud API Keys page. Response includes token, tokenRefId, sessionName, expiry, isActive.",
            ],
            [
              "3. TOTP",
              "On the API Keys page, use Generate TOTP token under the Generate API Key dropdown, name the key, then copy the TOTP token and secret or scan the QR in an authenticator app. Exchange at the same /v1/token/api/access endpoint with key_type totp and the current 6-digit totp. SDK: GrowwAPI.get_access_token(api_key=YOUR_TOTP_TOKEN, totp=pyotp.TOTP(secret).now()), then GrowwAPI(access_token).",
              { text: "Docs conflict. Python SDK: TOTP token and TOTP QR code — No Expiry. cURL: Uses API Key and Totp code — Requires daily approval on Groww Cloud Api keys page. The safest engineering reading: the TOTP secret is long-lived and can mint a fresh access token without a human typing a dashboard token, but the access token may still expire around the daily 6:00 AM window used by the other flows. Confirm expiry by reading the expiry field on a real token and by testing a run across 6:00 AM IST. Do not assume ‘no expiry’ applies to the access token itself.", tone: "warning" },
            ],
          ]}
        />
        <Text>Official Python TOTP sample (placeholders only):</Text>
        <CodeBlock
          code={`from growwapi import GrowwAPI\nimport pyotp\n\napi_key = \"YOUR_TOTP_TOKEN\"\ntotp_gen = pyotp.TOTP(\"YOUR_TOTP_SECRET\")\ntotp = totp_gen.now()\n\naccess_token = GrowwAPI.get_access_token(api_key=api_key, totp=totp)\ngroww = GrowwAPI(access_token)`}
        />
        <Text>Official cURL token request (TOTP):</Text>
        <CodeBlock
          code={`curl -X POST \"https://api.groww.in/v1/token/api/access\" \\\n  -H \"Authorization: Bearer <USER_API_KEY>\" \\\n  -H \"Content-Type: application/json\" \\\n  -d '{\"key_type\": \"totp\", \"totp\": \"<TOTP_CODE>\"}'`}
        />
        <Text>Security notes for the TOTP secret:</Text>
        <BulletList
          items={[
            "The TOTP secret is a standing credential. Anyone who has it can generate valid codes and request access tokens, up to the published auth rate limits (5 per second, 30 per minute, and 150 requests per 24 hours to /v1/token/api/access).",
            "Store it in a secrets manager or an encrypted env store, never in git, frontend code, screenshots, logs, or chat. Prefer generating the code in memory at refresh time.",
            "A server clock skew will produce bad TOTP codes; NTP on a correctly synced host matters.",
            "Revoke and rotate the TOTP token on the Groww Cloud keys page if it may have leaked.",
          ]}
        />

        <Text>
          Live quotes, LTP, OHLC, depth and option chain are on the paid plan (30 September 2026 blog). REST base is https://api.groww.in.
        </Text>
        <BulletList
          items={[
            "Quote (one instrument, full snapshot including depth, OHLC, volumes, 52-week range, OI fields): GET /v1/live-data/quote?exchange=NSE&segment=CASH&trading_symbol=NIFTY. SDK: groww.get_quote(...).",
            "LTP (up to 50 instruments per call): GET /v1/live-data/ltp?segment=CASH&exchange_symbols=NSE_RELIANCE,BSE_SENSEX. SDK uses exchange_trading_symbols (string or tuple). The parameter name differs slightly between cURL (exchange_symbols) and the SDK — implement both carefully.",
            "OHLC snapshot (up to 50): GET /v1/live-data/ohlc with the same segment and symbol list. This is the current session OHLC, not interval candles. Docs say use Historical Data for 1-minute or 5-minute candles. Segment FNO for derivatives, CASH for stocks and indices.",
            "Option chain plus Greeks: GET /v1/option-chain/exchange/{exchange}/underlying/{underlying}?expiry_date=YYYY-MM-DD. Separate Greeks endpoint under /v1/live-data/greeks/...",
          ]}
        />

        <Text>
          WebSocket / live feed: SDK GrowwFeed wraps Groww data streams. You need the instrument exchange_token from the instruments CSV. Official Python intro rate-limit notes: up to 1,000 subscriptions at a time. The 30 September 2026 blog instead cites 3,000 real-time subscriptions per user, 5 sessions per user, and an average response speed of 65 ms. Those last figures are blog-only, not in the official rate-limit table — design to the documented 1,000 until Groww unifies the numbers. Feed methods documented: LTP for equity/FNO; index values; market depth; order updates (equity and derivatives); FNO position updates. Callback or synchronous poll; feed.consume() is a blocking loop.
        </Text>
        <CodeBlock
          code={`from growwapi import GrowwFeed, GrowwAPI\n\ngroww = GrowwAPI(\"your_token\")\nfeed = GrowwFeed(groww)\n\ndef on_data_received(meta):\n    print(feed.get_ltp())\n\ninstruments_list = [\n    {\"exchange\": \"NSE\", \"segment\": \"CASH\", \"exchange_token\": \"2885\"},\n    {\"exchange\": \"NSE\", \"segment\": \"FNO\", \"exchange_token\": \"35241\"},\n]\nfeed.subscribe_ltp(instruments_list, on_data_received=on_data_received)\nfeed.consume()`}
        />

        <Text>
          Historical candles: preferred method is get_historical_candles / GET /v1/historical/candles with exchange, segment, groww_symbol, start_time, end_time, candle_interval. The older get_historical_candle_data is deprecated and “will be removed in future releases.” Backtesting page: CASH and FNO only; volume for equities and FNO; OI for FNO; data of equities, indices and FNO instruments are available from 2020. The (deprecated) historical-data page also publishes per-interval caps that do not obviously match “from 2020” for intraday.
        </Text>
        <Table
          columns={["Interval", "Max duration per request", "History available (table on historical-data page)"]}
          rows={[
            ["1 min", "7 days", "Last 3 months"],
            ["5 min", "15 days", "Last 3 months"],
            ["10 min", "30 days", "Last 3 months"],
            ["1 hour", "150 days", "Last 3 months"],
            ["4 hours", "365 days", "Last 3 months"],
            ["1 day", "1080 days (~3 years)", "Full history"],
            ["1 week", "No limit", "Full history"],
          ]}
        />
        <Callout tone="warning" lead="Inconsistent history depth">
          “Full history” versus “from 2020” versus “last 3 months” for intraday is not internally consistent across Groww pages. Probe with a paid key and cache whatever the API actually returns. Reddit users have also reported null open-interest and incomplete reliability.
        </Callout>

        <Text>Holdings, positions, instruments:</Text>
        <BulletList
          items={[
            "Holdings: GET /v1/holdings/user, SDK get_holdings_for_user. Documented as long-term equity delivery stocks in the demat account (ISIN, trading symbol, quantity, average price, pledge and lock quantities, T+1, and so on). Not mutual funds.",
            "Positions and margin sit under non-trading rate-limit buckets; use the portfolio and margin docs for fields.",
            "Instruments: downloadable CSV and SDK helpers get_all_instruments, get_instrument_by_groww_symbol, get_instrument_by_exchange_and_trading_symbol, get_instrument_by_exchange_token. Cache the CSV; refresh at least daily and on corporate-action days.",
          ]}
        />

        <Text>Rate limits (official table, type-level, not per endpoint). If one API in a type is exhausted, the rest of that type is limited until the window resets.</Text>
        <Table
          columns={["Type", "Includes", "Per second", "Per minute", "Other"]}
          rows={[
            ["Authentication", "Generate access token", "5", "30", "150 requests / 24 hours on /v1/token/api/access"],
            ["Orders", "Create, modify, cancel", "10", "250", "Blog also says 25 modifications per order (not in the table)"],
            ["Live Data", "Market quote, LTP, OHLC", "10", "300", "Shared bucket. Blog lists 300 market-data and 300 OHLC separately — that splits a bucket the official table treats as one."],
            ["Non-trading", "Order status/list, trades, positions, holdings, margin", "20", "500", ""],
          ]}
        />
        <Text>
          Error shape: HTTP 40x/50x with status FAILURE and codes such as GA000–GA007. A Reddit report in August 2026 claimed an additional undocumented throttle that lasted until about 5:30 AM the next morning (Groww support, per that post). Build observability for unexpected 429/GA003 and do not assume the published table is complete.
        </Text>

        <Text>
          Mutual fund support: not found in the official Trade API docs opened this turn. No MF scheme list, NAV, SIP, or MF-holdings endpoint appeared in the instruments, portfolio, live-data, or historical sections. Groww the consumer app is a major MF distributor; that is a different surface. For this dashboard, plan a separate MF pipeline (AMFI plus CAS import).
        </Text>

        <Text>
          Static IP / algo rules from April 2026: if the dashboard ever places orders via API from your own server, expect the exchange/broker static-IP regime that took effect 1 April 2026. Angel One’s explainer (updated 13 March 2026, 4:35 pm IST on the page) describes NSE implementation standards: API orders from a registered primary static IP for client-generated algos; a 10 orders-per-second threshold per exchange/segment (above that, algo registration); and a stated prohibition on market and IOC orders for algorithmic trading. A Groww-associated account, @TradeWithGroww_ on 31 March 2026 at 8:36 pm IST (https://x.com/TradeWithGroww_/status/2038996435870621738), also posted that from 1 April, order placement must come from a static whitelisted IP. Confirm Groww’s own current IP-whitelist steps in the API console before deploying order code. A read-only research dashboard does not need this; an execution engine does.
        </Text>
      </Section>

      <Section heading="7. Other real-time routes — comparison" id="realtime">
        <Text>
          Figures below are what official pages said when opened on 13 November 2026, IST, unless noted. Brokers change plans; re-verify before signing up. “Free” never includes brokerage, STT, or GST on paid plans.
        </Text>
        <Table
          columns={["Provider", "Cost (stated)", "Auth / token life", "Live / WebSocket", "Rate limits (stated)", "Notes / ToS"]}
          rows={[
            [
              "Groww Trade API",
              "Trial free without live data and backtesting; paid Rs 499/month + tax or Rs 4,999/year + tax",
              "UI token expires 6:00 AM; key+secret needs daily approval; TOTP secret ‘no expiry’ in SDK, daily-approval wording in cURL",
              "Yes (paid). Feed plus REST quote/LTP/OHLC/depth. Docs: 1,000 subs; blog: 3,000",
              "See the Groww table in section 6",
              "No MF API found. MCX contradicted in docs. Personal Groww account required.",
            ],
            [
              "Zerodha Kite Connect",
              "Official support: Personal free (orders, GTT, alerts, margins, portfolio; no historical or real-time data). Connect Rs 500/app/month adds WebSocket plus historical candles. From October 2026, paid users with at least Rs 2,000 brokerage in a calendar month get 500 credits (Rs 500) for the next month. A Kite forum reply on 3 November 2026 said the threshold was revised to Rs 500 from 5 November 2026 — the support article fetched this turn still said Rs 2,000; reconcile before budgeting. https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/what-are-the-charges-for-kite-apis",
              "Daily login; access tokens are widely reported to die around 6 AM (also mentioned in a March 2026 Reddit thread). Official exceptions doc is about rate limits, not a legal opinion on SEBI daily invalidation.",
              "Yes, on Connect. Historical candles included on Connect.",
              "Docs (https://kite.trade/docs/connect/v3/exceptions/): quote 1 req/s; historical 3 req/s; orders and other endpoints 10 req/s; 400 orders/min; 5,000 orders/user/API key/day; 25 modifications per order.",
              "Mature, widely used. GST on the Rs 500 is not clearly stated on the support page fetched. Startup products can write to talk@rainmatter.com for a free tier (same page).",
            ],
            [
              "Upstox",
              "Official API page (https://upstox.com/trading-api/): trading and market-data APIs free (Rs 0). A Rs 10/order algo offer is stated as valid till 31 December 2026 (not GTT).",
              "OAuth-style app flow (see developer docs).",
              "Yes: WebSocket, including tick-by-tick; option chain with Greeks; depth-30 listed as coming soon on the marketing page.",
              "Marketing page: 50 requests/sec for order placements and for OHLC/quotes; non-order API latency claimed under 100 ms. A fuller official limit schedule was not independently extracted from the docs index this turn.",
              "Has a Fundamentals API (balance sheet, cash flow by ISIN) in the developer index — worth reading if you want fundamentals without scraping. Still a broker ToS, not a redistribution licence.",
            ],
            [
              "Angel One SmartAPI",
              { text: "Widely described as free; I could not retrieve the FAQ page body (empty fetch) this turn, so I am not quoting a price from a secondary summary.", tone: "warning" },
              "App keys; from 1 April 2026, API order execution from a registered static IP for client-generated algos (Angel One article, 13 March 2026, 4:35 pm IST).",
              "Yes (historical plus WebSocket are part of the product; confirm current docs).",
              "Article: standard TOPS 10 orders/sec per exchange/segment; above that, exchange registration. Detailed per-endpoint REST limits were not verified from the live docs this turn.",
              "Re-open https://smartapi.angelone.in/docs before locking a design. Article: https://www.angelone.in/news/market-updates/what-s-changing-in-angel-one-s-smartapi-access-from-april-1-2026",
            ],
            [
              "Dhan HQ",
              "Trading APIs described as free for Dhan users. Data API: Rs 499 plus taxes per month, renews every 30 days (https://dhan.co/support/platforms/dhanhq-api/how-does-the-dhanhq-data-api-subscription-work/).",
              "Access token; support articles discuss TOTP and browser login for token generation — read current auth docs.",
              "Live market feed (paid data API).",
              "Support: non-trading 20/s; orders 10/s; data 5/s; quote 1/s. Points to https://docs.dhanhq.co/api/v2/#rate-limit for the full matrix (daily caps were not in the short FAQ body).",
              "Separate trading versus data SKUs — a research dashboard that needs live ticks pays for data even if orders are free.",
            ],
            [
              "Fyers API v3",
              "Standard plan free. Prime is a paid subscription (exact Prime rupee price was not clearly isolated on the plans page opened). Plans page last updated 14 October 2026.",
              "OAuth auth-code flow. Docs: access tokens expire daily at 6:30 AM (generate a new one after 6:30 AM). TOTP is used in the login path, not as a documented first-class no-dashboard API grant like Groww’s TOTP token. https://fyers.in/api-docs/v3/api/authentication/individual-app/validate-auth-code/",
              "Yes. Standard: data socket 100 symbols; TBT 1 symbol. Prime: 5,000 and 15 respectively.",
              "Standard data: 5/s, 50/min, 5,000/day. Standard transaction + user info: 10/s, 200/min, 100,000/day. Prime raises data to 10/s, 500/min, 500,000/day. Exceeding the per-minute limit more than 3 times in a day blocks the user for the rest of the day. https://fyers.in/api-docs/v3/getting-started/plans-and-limits/",
              "Static IP required for order placement, not for data APIs, per the product page. Reddit users in r/IndiaAlgoTrading often cite Fyers as relatively mature for algo work (anecdotal).",
            ],
            [
              "Shoonya (Finvasia)",
              "FAQ pages state developer APIs are free for eligible users; normal brokerage still applies.",
              "See current Shoonya auth docs (not fully opened this turn).",
              "WebSocket: one connection per session; multiplex symbols.",
              "Official rate-limits page uses approximations: orders ~10 req/s; REST market data ~1 req/s per instrument; historical has a lower burst allowance. It warns exact ceilings may change without notice. https://www.shoonya.com/api-documentation/rate-limits",
              "Prefer WebSocket over REST polling, as the docs themselves say.",
            ],
            [
              "NSE official feeds (NSE Data & Analytics)",
              "Commercial tariff; board-approved pricing. Tariff sheet for domestic/international clients is linked from the data-vending page, effective 1 April 2026 (page updated 24 April 2026). Non-commercial research may have reduced fees or waivers at the board’s discretion — not a free public API.",
              "Contract (Relevant Agreement) with NSE Data & Analytics.",
              "Licensed live, delayed, snapshot, EOD and historical products — not the public website.",
              "As contracted.",
              "Do not scrape nseindia.com. NSE Data terms prohibit systematic or automated collection (scraping, mining, harvesting) and republication without written consent. Market data is licensed; ownership stays with NSE/NSE Data. Non-display (server-side) use typically needs a non-display agreement. Policy: https://www.nseindia.com/static/market-data/nse-data-policy (updated 11/12/2025 on the page). Vending: https://www.nseindia.com/static/nse-data-and-analytics/data-information-vending",
            ],
            [
              "AMFI NAV",
              "Free official daily NAVs. Not real-time.",
              "None for the public file.",
              "No. End-of-day NAV.",
              "Fetch once per business day. AMFI historical download is limited to 90 days at a time on the NAV History UI.",
              "Primary file commonly used: https://portal.amfiindia.com/spages/NAVAll.txt; portal: https://www.amfiindia.com/net-asset-value/nav-download. I did not see an official after-9-PM-IST timestamp on the pages opened; many developers assume a late-evening publish — confirm empirically and cache.",
            ],
            [
              "mfapi.in",
              "Free, no auth.",
              "None.",
              "No; it exposes NAV history as JSON (a convenience wrapper, not AMFI itself).",
              "Docs say rate limiting exists for fair use and ask you to cache; no numeric quota published.",
              "Unofficial. Fine for a prototype; do not make it a single point of production truth. Prefer AMFI files and reconcile. https://www.mfapi.in/docs/",
            ],
            [
              "News / sentiment",
              "Vendor-priced (NewsAPI, GDELT, licensed wires) or official RSS (PIB, SEBI, RBI).",
              "Vendor keys.",
              "Near-real-time only if you pay for a firehose. RSS is delayed and sparse.",
              "Vendor-specific.",
              "Publisher copyright applies. Do not scrape article HTML into a redistributable corpus.",
            ],
          ]}
        />
      </Section>

      <Section heading="8. Recommended real-time architecture" id="architecture">
        <Diagram
          direction="vertical"
          nodes={[
            { id: "auth", label: "Auth worker", detail: "TOTP → access token after 6:00 AM IST", kind: "box" },
            { id: "feed", label: "GrowwFeed ingest", detail: "Market hours, watchlist only", kind: "box" },
            { id: "redis", label: "Redis last-tick cache", detail: "UI and alerts read here", kind: "box" },
            { id: "alerts", label: "Alerts engine", detail: "Bar-close rules + dedupe", kind: "box" },
            { id: "batch", label: "Nightly batch", detail: "AMFI NAV, filings, tax lots", kind: "box" },
            { id: "fallback", label: "Licensed fallback broker", detail: "Only if a second account exists", kind: "decision" },
            { id: "ui", label: "Dashboard + notify", detail: "No auto-trade in v1", kind: "terminal" },
          ]}
          edges={[
            { from: "auth", to: "feed", label: "token" },
            { from: "feed", to: "redis", label: "ticks" },
            { from: "redis", to: "alerts" },
            { from: "redis", to: "ui" },
            { from: "alerts", to: "ui", label: "push / email" },
            { from: "batch", to: "ui", label: "EOD plane" },
            { from: "feed", to: "fallback", label: "if socket down", dashed: true },
            { from: "fallback", to: "redis", dashed: true },
          ]}
        />
        <Steps
          steps={[
            {
              title: "Split the product into two data planes",
              detail:
                "A long-term plane (EOD prices, fundamentals, AMFI NAVs, tax lots, quarterly filings) and a short-term plane (WebSocket LTP/depth for a small watchlist). Most mutual-fund and multi-year equity decisions never need the short-term plane.",
            },
            {
              title: "Auth worker",
              detail:
                "A single locked job, shortly after the documented daily expiry (treat 6:00 AM as IST until proven otherwise), mints a new Groww access token via TOTP, stores only the access token in memory or Redis with a TTL, and increments a 24-hour counter so you stay under 150 token calls. Retry with jitter on failure; never loop the token endpoint.",
            },
            {
              title: "Ingest",
              detail:
                "During NSE/BSE hours (about 9:15–15:30 IST, plus pre-open if you care), run one GrowwFeed process: subscribe LTP (and depth only for names that need it), write the last tick into Redis. Do not poll REST LTP in a tight loop — you will burn the 10/s, 300/min live-data budget.",
            },
            {
              title: "Cache and fan-out",
              detail:
                "The dashboard UI reads Redis, not the broker, for ticks. REST quote/OHLC is for snapshots and recovery after a socket drop, with a token bucket per Groww type.",
            },
            {
              title: "Alerts engine",
              detail:
                "A rules process evaluates user rules on bar-close (for DMA/RSI/MACD) or on tick (for price/stop alerts), with dedupe keys (rule id + instrument + session) so a noisy socket does not spam. Deliver via push, email or Telegram; default is notify, not order.",
            },
            {
              title: "Rate-limit handling",
              detail:
                "Token bucket plus exponential backoff on 429/GA003. If a longer undocumented block appears (the Reddit 5:30 AM report), trip a circuit breaker, alert the user, and fall back to the EOD plane rather than hammering auth.",
            },
            {
              title: "Fallback provider",
              detail:
                "Only if you have a second licensed broker account and accept a second ToS (for example Upstox, which currently advertises free market-data APIs, or Kite Connect). Abstract a MarketDataPort with Groww as primary. Degrade gracefully to last Redis tick, then previous close. Do not fall back to NSE website scraping — ToS risk and brittle blocks (a March 2026 r/IndianStockMarket post described NSE blocking AWS IPs and flaky empty responses).",
            },
            {
              title: "MF and fundamentals path (batch)",
              detail:
                "After market close, pull AMFI NAVAll, TER sheets, and a licensed fundamentals source. Nightly jobs compute ratios, rolling returns, and tax-lot marks.",
            },
            {
              title: "Secrets and no auto-trade in v1",
              detail:
                "Treat the TOTP secret and API keys as production secrets. No keys in the repo. If you add execution later, host on a static IP, stay under 10 orders/sec, and keep a hard kill-switch. Groww Cloud can host scripts and may reduce your IP burden; Reddit users still reported rate limits on Cloud. Read current Groww Cloud terms before betting the architecture on it.",
            },
          ]}
        />
      </Section>

      <Section heading="9. Recommended data sources and APIs" id="sources-apis">
        <Table
          columns={["Need", "Preferred source", "Avoid"]}
          rows={[
            [
              "Live equity/FNO ticks, holdings, orders",
              "Groww Trade API (paid data) given you already have a Groww account; optional second broker as standby",
              "Scraping NSE/BSE sites",
            ],
            [
              "EOD / historical bars for indicators",
              "Groww historical/backtesting APIs (paid), or Kite Connect, Fyers or Upstox under their plans",
              "Undocumented website XHR endpoints",
            ],
            [
              "Mutual-fund NAVs and TER",
              "AMFI official files; scheme documents; factsheets",
              "Relying solely on mfapi.in; scraping AMC pages",
            ],
            [
              "Fund holdings, overlap, manager tenure",
              "AMC factsheets, AMFI, registrar disclosures, or a licensed MF data vendor",
              "Copying Value Research or Morningstar pages into your database without a licence",
            ],
            [
              "Stock fundamentals, shareholding",
              "A licensed vendor, exchange corporate filings, or a broker fundamentals API (for example Upstox Fundamentals, if the licence fits). Screener.in is excellent for interactive research; its terms (last updated 1 August 2018) grant only personal, non-commercial, transitory viewing and forbid copying, commercial use, public display, and mirroring: https://www.screener.in/guides/terms/",
              "Building a production pipeline on Screener, Tickertape unofficial JSON, or Trendlyne pages. Trendlyne terms forbid redistribution and machine-readable databases without written authorisation: https://trendlyne.com/terms/",
            ],
            [
              "Index valuation, VIX, FPI flows",
              "NSE Indices reports, NSE VIX reports, NSDL/NSE flow reports, under licence or permitted download",
              "Scraping unofficial Nifty PE blogs as the system of record",
            ],
            [
              "News",
              "Licensed API or official RSS",
              "Unlicensed full-text scraping",
            ],
          ]}
        />
      </Section>

      <Section heading="10. Engineering spec" id="spec">
        <Text>Modules / screens:</Text>
        <NumberedList
          items={[
            "Today / cockpit: portfolio value, day change, open alerts, macro strip (Nifty PE, India VIX, last FPI print, next RBI date), disclaimer banner.",
            "Holdings: equity from Groww holdings API; mutual funds from CAS or statement import; lot-level cost, XIRR, weight, overlap, tax characterisation.",
            "Name / scheme dossier: fundamentals table, peer comps, shareholding trend, chart with overlay of user-selected indicators, filings and news list. No auto BUY badge.",
            "Screener: user-defined fundamental and technical filters with editable thresholds (seeded from section 1, clearly labelled as heuristics).",
            "Fund explorer: category, direct TER, rolling returns, manager tenure, overlap versus current book, exit load, SIP calculator.",
            "Rules and alerts: per-instrument, per-horizon rules; a paper journal of fired alerts versus subsequent outcome (for the user’s review, not as a marketed track record).",
            "Tax lot desk: proposed sells with STCG/LTCG/exit-load preview.",
            "Settings: risk percent, default indicator parameters, horizon tags, secret/API status, execution armed off by default.",
          ]}
        />
        <Text>
          Data model entities: Instrument (exchange, segment, symbol, groww_symbol, exchange_token, ISIN), Scheme (AMFI code, ISIN, AMC, category, plan direct/regular), PriceBar, LiveQuote, FundamentalSnapshot, ShareholdingSnapshot, CorporateAction, NAVSnapshot, FundMetricSnapshot, Holding, Lot, CashFlow (for XIRR), AlertRule, AlertEvent, MacroSnapshot, NewsItem, UserSettings, BrokerConnection (encrypted).
        </Text>
        <Text>Refresh frequencies (IST):</Text>
        <BulletList
          items={[
            "Live ticks: market hours only, WebSocket, watchlist-capped.",
            "Indicator bars for short-term rules: 1- or 5-minute bars if that book is in use; otherwise end of day.",
            "AMFI NAV and TER: once on business evenings, after the file updates.",
            "Fundamentals and shareholding: on results and quarterly SHP dates; weekly reconciliation.",
            "Index PE/PB, VIX, FPI: daily after official publication.",
            "News: 15–60 minutes, or a vendor stream.",
            "Token refresh: daily after documented expiry, with a health check at 8:45 AM IST before cash-market open.",
          ]}
        />
        <Text>
          Suggested stack (brief): backend Python 3.11+ (official growwapi plus pyotp), FastAPI, Postgres, Redis, a job runner. Frontend: any simple React or Next app. Secrets in an environment vault, not the repo. Optional second broker adapter behind a port interface. Hosting: a Mumbai VM, or Groww Cloud if you later add execution and want a broker-hosted static-IP story — read the latest Cloud terms first. Do not ship v1 as a distributed advice product.
        </Text>
      </Section>

      <Section heading="11. What people on Reddit, Hacker News and X actually say" id="social">
        <Text>
          These are anecdotes, not product requirements. Sample sizes are small; I am not treating any comment as a benchmark.
        </Text>
        <Text>Reddit</Text>
        <BulletList
          items={[
            "r/IndiaAlgoTrading, 19 August 2026, 6:59 pm UTC (12:29 am IST on 20 August) — https://www.reddit.com/r/IndiaAlgoTrading/comments/1vsvon8/my_experience_moving_to_algo_trading_with_groww/ — Groww Cloud praised for removing the need to run your own server or static IP. Complaints: commodity orders rejected despite docs; rate-limit docs only list per-second and per-minute limits, but the author hit a block that support said resets at 5:30 AM the next morning. Replies pointed some users toward Fyers for algo maturity, including MCX.",
            "r/IndiaAlgoTrading, 30 July 2026 — https://www.reddit.com/r/IndiaAlgoTrading/comments/1vaqo5a/groww_api_anyone/ — one user, after six months, said Groww historical data is not 100% reliable and may return null OI. Another, after a week, said no MCX backtest data, Nifty 1-minute futures and options looked okay, and reported the auth endpoint returning rate-limit errors during a multi-hour outage despite very low request rates. A short reply: Upstox greater than Groww.",
            "r/IndianStockMarket, March 2026 — https://www.reddit.com/r/IndianStockMarket/comments/1ryqoao/building_an_automated_intraday_stock_picker_on/ — Groww API Key + Secret described as needing daily manual approval; token expires 6 AM IST; the poster asked whether TOTP avoids that. NSE scraping from AWS Mumbai was unreliable (~70%) and sometimes blocked. A commenter said Kite Connect is about Rs 500/month (not Rs 2,000) and that daily token expiry is a fact of life under current rules.",
            "r/IndiaAlgoTrading, 6 August 2026 — https://www.reddit.com/r/IndiaAlgoTrading/comments/1vh3obr/how_are_you_automating_daily_broker_api_login/ — many algo users say TOTP plus a morning token script is how they avoid Selenium; others warn not to store TOTP secrets casually.",
            "r/IndiaInvestments historically treats Screener.in as a favoured interactive fundamental tool and discusses custom screens (PE, ROE, pledge). That is a research workflow, not a licence to pipe Screener into an app. Threads include https://www.reddit.com/r/IndiaInvestments/comments/dbzpdr/what_are_your_favorite_screens_on_screenerin/ and https://www.reddit.com/r/IndiaInvestments/comments/i5ueyz/what_tools_do_you_guys_use_for_analysis/.",
          ]}
        />
        <Text>
          Hacker News: recent Show HN posts about Indian or privacy-first portfolio trackers — for example FinBodhi (https://news.ycombinator.com/item?id=45800117), Dhan360 (https://news.ycombinator.com/item?id=49096374), and a cross-broker tracker (https://news.ycombinator.com/item?id=47143238) — cluster around local-first data, P&L, and allocation, not around promising timed buy/sell calls. That is a healthier product shape for a personal dashboard.
        </Text>
        <Text>
          X (public search, 13 November 2026, IST): search for substantive Groww Trade API developer experience was thin. I found a 17 October 2026, 1:28 pm IST complaint from @dhileep_logu (https://x.com/dhileep_logu/status/2111366294012580251) about a Groww Trade API live-feed WebSocket issue, and a lot of October 2025 product and IPO coverage of Groww Cloud (for example @moneycontrolcom, 30 October 2025, 9:06 am IST, https://x.com/moneycontrolcom/status/1983739718748794970). Treat X as weak evidence on API quality; Reddit had more first-hand detail. Retail finance posts on X overwhelmingly repeat “don’t time the market; time in the market” and SIP discipline (examples: @sanjaykathuria, 25 July 2025, https://x.com/sanjaykathuria/status/1948707302657200221; @MoneyBuddy_, 3 February 2025, https://x.com/MoneyBuddy_/status/1886472667517350352). Many of these posts mix slogans with unaudited return figures — use them as sentiment, not as data.
        </Text>
      </Section>

      <Section heading="12. Where I would push back" id="pushback">
        <Text>
          You asked for an honest critique where the evidence supports it. These are the places I would not build the brief as written.
        </Text>
        <Callout tone="warning" lead="1. The dashboard cannot tell you the exact name, price, and moment to buy or sell">
          A WhiteOak Capital study, reported by Outlook Money (updated 27 August 2026, 2:02 pm on the article), looked at SIPs into a BSE Sensex TRI tracker from August 1996 to July 2026. A “lucky” investor who hit the best day of every month earned 13.75% annualised; an “unlucky” investor who hit the worst day earned 13.27%; a disciplined investor who simply invested on the 15th earned 13.53%. Perfect monthly timing was worth less than half a percentage point. In another comparison, starting a Rs 10,000 monthly SIP at the January 2008 peak produced 11.85% annualised by July 2026 and a final value of Rs 75.38 lakh; waiting 14 months to buy the March 2009 bottom produced 11.84% but only Rs 64.73 lakh, because Rs 1.40 lakh of contributions never went in. Source: https://www.outlookmoney.com/invest/timing-the-market-work-vs-time-in-the-market-30-year-sensex-study-shows-which-strategy-works-for-sips. I did not independently re-run the study; it is a single-firm backtest reported in the press, but the direction is consistent with AMFI’s own SIP education (discipline and averaging, no guarantee) and with Vanguard’s finding that investing a lump sum immediately outperformed staged cost-averaging about two-thirds of the time in historical and simulated markets, because cash dragged (https://corporate.vanguard.com/content/dam/corp/research/pdf/cost_averaging_invest_now_or_temporarily_hold_your_cash.pdf — global markets, not India-only). Frame every when-to-buy-or-sell feature as an optional alert on rules you understand, and keep a journal. Do not ship a model that names a stock and a price as if that were a solved problem.
        </Callout>
        <Callout tone="warning" lead="2. Real-time data is the wrong default for the long-term half of this product">
          You want to pick good stocks and mutual funds and also know when to buy and sell, including a short-term book and a long-term book. Mutual-fund NAVs are officially once a day. Valuation ratios, shareholding, TER, rolling returns and tax lots move at filing speed, not tick speed. Paying Groww Rs 499 a month plus 18% tax (or Rs 4,999 a year plus tax) buys live quotes, option chain, Greeks and historical candles that a long-term SIP book barely uses. I would make the paid live feed an add-on for a small short-term watchlist, and make end-of-day the system of record for everything else. Otherwise you will overfit the product to intraday noise.
        </Callout>
        <Callout tone="warning" lead="3. Groww is a reasonable primary broker API — not a complete market-data or mutual-fund platform">
          Official gaps and contradictions matter for a build: no MF endpoints found; live data excluded from the free trial; MCX promised in one intro and ruled out in another, with a Reddit rejection code to match; TOTP “no expiry” versus “daily approval”; 1,000 versus 3,000 feed subscriptions; a possible undocumented daily throttle; historical-depth tables that disagree; reports of null OI and an auth outage. Use Groww because you already have the account and TOTP is the least painful official path, but budget engineering time for a second data port and a separate AMFI stack. Do not tell the team that Groww will give you everything, including funds and always-on tokens.
        </Callout>
        <Callout tone="danger" lead="4. Storing a TOTP secret is a standing back door into your trading account">
          TOTP is attractive precisely because it removes the daily click. That also means the secret is equivalent to a non-expiring second factor. If it leaks from a .env file, a backup, or a log, an attacker can mint tokens all day within Groww’s 150/24h cap and, if order APIs are enabled, place trades. Several Reddit algo traders use this pattern; at least one comment in the August 2026 login thread was simply not to store TOTP. If you store it, use a vault, encrypt at rest, rotate on any suspicion, and keep order-placement disabled until you have explicitly armed it.
        </Callout>
        <Callout tone="warning" lead="5. Scraping NSE, Screener, Tickertape or Trendlyne is a ToS and licensing problem, not a clever shortcut">
          NSE requires a data agreement for market data and forbids automated harvesting in vendor terms. Screener’s licence is personal transitory viewing and forbids copying and mirroring. Trendlyne forbids putting its information into a searchable machine-readable database without written permission. Reddit and HN developers often still poke unofficial JSON; that is not a licence, and those endpoints break. Budget a real fundamentals source, or start narrower (filings plus AMFI plus your broker) and add vendors later.
        </Callout>
        <Callout tone="warning" lead="6. Do not over-engineer v1">
          A first useful version is imported holdings, AMFI NAVs, a fundamentals dossier from a licensed or filing-based source, tax-lot previews, a news strip, and a small set of editable alerts. WebSocket meshes, multi-broker failover, option Greeks, and a signal engine that looks like advice can wait. HN’s better personal-finance show-and-tells are boring ledgers, not prediction machines. Complexity here is not free: it burns rate limits, creates false precision, and can wander into SEBI-shaped territory if you later share the tool.
        </Callout>
        <Callout tone="warning" lead="7. Hard-coded ratio cutoffs will mis-rank entire sectors">
          Varsity’s 25% ROE and 20% GPM checklist is one educator’s starting point, and even that chapter says you must invent your own list. Banks, NBFCs, high-growth and cyclical businesses will fail mechanical industrial cutoffs. Seed the screener with those heuristics, force them to be editable, and show peer context beside every flag.
        </Callout>
      </Section>

      <Section heading="13. Open questions and risks" id="risks">
        <BulletList
          items={[
            "Confirm Groww TOTP access-token expiry across a 6:00 AM IST boundary, and whether any Cloud daily approval still applies. Official pages conflict.",
            "Confirm live historical depth and OI quality with a paid key before promising backtests.",
            "Confirm MCX with a non-production test; assume unsupported.",
            "Reconcile Zerodha’s official Rs 2,000 brokerage-credit threshold with the 3 November 2026 forum note of Rs 500 from 5 November 2026.",
            "Re-read Income-tax Act, 2025 section numbers (and Finance Act 2026) before hard-coding 111A/112A/50AA into legal text in the UI. Rates on the ITD page should be re-checked at each financial-year start.",
            "AMFI tax webpage heading still says FY 2024-25 — do not treat it as the only authority for FY 2026-27.",
            "Angel One official rate-limit table was not successfully fetched this turn.",
            "Investopedia PEG and 2% / ATR-stop pages returned HTTP 402 this turn; those popular heuristics are not independently verified here.",
            "India VIX and Nifty PE should be wired only through official or licensed feeds, not unofficial mirrors.",
            "If this dashboard is ever shared, sold, or used to send personalised buy/sell calls, get a securities lawyer to review SEBI IA/RA exposure. This page is not legal advice.",
            "Public X search did not yield a rich Groww API developer corpus; treat that coverage as incomplete, not as a clean bill of health.",
          ]}
        />
      </Section>

      <Section heading="14. Source list" id="sourcelist">
        <Text>
          Nothing here is a recommendation to buy, sell, or hold any security or mutual-fund scheme, or to use any particular broker. Capital-market investments are subject to market risk. Tax treatment depends on personal facts; consult a qualified tax professional before acting.
        </Text>
        <LinkCards
          numbered
          links={[
            { title: "ITD Capital Gain explainer", site: "incometaxindia.gov.in", date: "Opened 13 Nov 2026, IST", href: "https://www.incometaxindia.gov.in/w/capital-gain" },
            { title: "PIB on the Income-tax Act, 2025", site: "pib.gov.in", date: "Posted 3 Sep 2025, 10:07 AM as printed", href: "https://www.pib.gov.in/PressNoteDetails.aspx?ModuleId=3&NoteId=155137&lang=2&reg=3" },
            { title: "AMFI tax regime for mutual funds", site: "amfiindia.com", href: "https://www.amfiindia.com/investor/knowledge-center-info?zoneName=TaxRegimeForMutualFunds" },
            { title: "ICICI Prudential Tax Reckoner 2026-27", site: "icicipruamc.com", href: "https://www.icicipruamc.com/blob/knowledgecentre/tax_reckoner/Tax%20Reckoner%202026-27.pdf" },
            { title: "SEBI Investment Advisers Regulations PDF", site: "sebi.gov.in", date: "Last amended 16 Dec 2024 in this PDF", href: "https://www.sebi.gov.in/sebi_data/attachdocs/feb-2025/1740726382475.pdf" },
            { title: "SEBI Research Analysts Regulations page", site: "sebi.gov.in", date: "Last amended 25 Nov 2025", href: "https://www.sebi.gov.in/legal/regulations/nov-2025/securities-and-exchange-board-of-india-research-analysts-regulations-2014-last-amended-on-november-25-2025-_98248.html" },
            { title: "SEBI circular on direct vs regular disclosures", site: "sebi.gov.in", date: "5 Nov 2024", href: "https://www.sebi.gov.in/sebi_data/attachdocs/nov-2024/1730809272616.pdf" },
            { title: "AMFI TER of MF schemes", site: "amfiindia.com", href: "https://www.amfiindia.com/ter-of-mf-schemes" },
            { title: "AMFI investor booklet", site: "amfiindia.com", href: "https://www.amfiindia.com/uploads/AMFI_Understanding_Mutual_Funds_IAP_Booklet_Final_Website_version_860a5b77aa.pdf" },
            { title: "AMFI NAV download", site: "amfiindia.com", href: "https://www.amfiindia.com/net-asset-value/nav-download" },
            { title: "AMFI NAVAll.txt", site: "portal.amfiindia.com", href: "https://portal.amfiindia.com/spages/NAVAll.txt" },
            { title: "Varsity Financial Ratio Analysis Part 1", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/financial-ratio-analysis/" },
            { title: "Varsity Financial Ratios Part 3", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/financial-ratios-part-3/" },
            { title: "Varsity Investment Due Diligence", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/investment-due-diligence/" },
            { title: "Varsity Moving Averages", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/moving-averages/" },
            { title: "Varsity Indicators Part 1 (RSI)", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/indicators-part-1/" },
            { title: "Varsity Indicators Part 2 (MACD)", site: "zerodha.com", href: "https://zerodha.com/varsity/chapter/indicators-part-2/" },
            { title: "Groww Python SDK intro", site: "groww.in", href: "https://groww.in/trade-api/docs/python-sdk" },
            { title: "Groww cURL intro", site: "groww.in", href: "https://groww.in/trade-api/docs/curl" },
            { title: "API Trading on Groww", site: "groww.in", date: "30 Sep 2026", href: "https://groww.in/blog/api-trading-on-groww" },
            { title: "Kite Connect API charges", site: "zerodha.com", href: "https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/what-are-the-charges-for-kite-apis" },
            { title: "Kite Connect rate limits", site: "kite.trade", href: "https://kite.trade/docs/connect/v3/exceptions/" },
            { title: "Upstox Trading API", site: "upstox.com", href: "https://upstox.com/trading-api/" },
            { title: "Dhan Data API subscription", site: "dhan.co", href: "https://dhan.co/support/platforms/dhanhq-api/how-does-the-dhanhq-data-api-subscription-work/" },
            { title: "Dhan API rate limits", site: "dhan.co", href: "https://dhan.co/support/platforms/dhanhq-api/what-are-the-api-rate-limits-for-dhan/" },
            { title: "Fyers API plans and limits", site: "fyers.in", date: "Last updated 14 Oct 2026", href: "https://fyers.in/api-docs/v3/getting-started/plans-and-limits/" },
            { title: "Shoonya API rate limits", site: "shoonya.com", href: "https://www.shoonya.com/api-documentation/rate-limits" },
            { title: "Angel One SmartAPI changes from 1 Apr 2026", site: "angelone.in", date: "13 Mar 2026, 4:35 pm IST", href: "https://www.angelone.in/news/market-updates/what-s-changing-in-angel-one-s-smartapi-access-from-april-1-2026" },
            { title: "NSE Data Sharing and Usage Policy", site: "nseindia.com", date: "Updated 11/12/2025 on the page", href: "https://www.nseindia.com/static/market-data/nse-data-policy" },
            { title: "NSE Data and Info Vending", site: "nseindia.com", date: "Updated 24 Apr 2026", href: "https://www.nseindia.com/static/nse-data-and-analytics/data-information-vending" },
            { title: "Screener.in terms", site: "screener.in", date: "1 Aug 2018", href: "https://www.screener.in/guides/terms/" },
            { title: "Trendlyne terms", site: "trendlyne.com", href: "https://trendlyne.com/terms/" },
            { title: "mfapi.in docs", site: "mfapi.in", href: "https://www.mfapi.in/docs/" },
            { title: "Outlook Money / WhiteOak SIP timing study", site: "outlookmoney.com", date: "Updated 27 Aug 2026", href: "https://www.outlookmoney.com/invest/timing-the-market-work-vs-time-in-the-market-30-year-sensex-study-shows-which-strategy-works-for-sips" },
            { title: "Vanguard cost-averaging paper", site: "corporate.vanguard.com", href: "https://corporate.vanguard.com/content/dam/corp/research/pdf/cost_averaging_invest_now_or_temporarily_hold_your_cash.pdf" },
            { title: "NSE Indices reports (P/E, P/B, yield)", site: "niftyindices.com", href: "https://www.niftyindices.com/reports" },
          ]}
        />
      </Section>

      <Divider />
      <BackToTop />
    </Page>
  );
}


