import Big from 'big.js'
import type { FundBacktestMonth, FundSelectionResult } from '../api/backtesting'

/** Each tested way of choosing stocks or sectors: what it does, how often, and where its full page is. */
export interface Strategy {
  name: string
  path: string
  /** Follows "Open" in the link to its full page. */
  page: string
  cadence: string
  selection: string
  output: string
  evidence: string
}

export const FUND_PICKS: Strategy = {
  name: 'Fund picks',
  page: 'the full Fund picks page',
  path: '/picks',
  cadence: 'Monthly disclosure',
  selection: 'Rank stocks by their combined weight in diversified equity funds. Select the top 25.',
  output: 'A portfolio target for each stock, capped at 10%.',
  evidence: 'One-month price return at target weights, compared with the Nifty 50.',
}

export const TREND_20: Strategy = {
  name: 'Trend 20',
  page: 'the full Trend 20 page',
  path: '/trend-20',
  cadence: 'May and November',
  selection: 'Rank the 200 most traded eligible stocks by their 6- and 12-month returns relative to volatility.',
  output: '20 equal slots. Retention and sector rules decide which stocks stay or enter.',
  evidence: 'A whole-share portfolio replay with drawdowns, charges, tax and two benchmarks.',
}

export const MIDCAP_TREND_20: Strategy = {
  name: 'Midcap Trend 20',
  page: 'the full Midcap Trend 20 page',
  path: '/midcap-trend-20',
  cadence: 'May and November',
  selection: 'Trend 20’s rule on the stocks ranked 101 to 300 by traded value.',
  output: '20 equal slots, with the same retention and sector rules as Trend 20.',
  evidence: 'The same whole-share portfolio replay as Trend 20, from May 2012.',
}

export const BOUGHT_MORE: Strategy = {
  name: 'Bought more',
  page: 'the Bought more list on Fund picks',
  path: '/picks?list=conviction',
  cadence: 'Monthly disclosure',
  selection:
    'Find existing holdings where schemes from at least three fund houses bought shares and increased their allocation.',
  output: 'Up to 25 stocks ranked by allocation increases. The list informs research.',
  evidence: 'An experimental equal-weight basket over the same month as Fund picks.',
}

export const DAILY_CALLS: Strategy = {
  name: 'Daily calls',
  page: 'Today',
  path: '/',
  cadence: 'Every trading day',
  selection:
    'Score each stock on its Trend 20 momentum rank and its price against its 50- and 200-day averages. Buy strong uptrends; sell when both have turned.',
  output: 'Today’s sells, trims and buys for your Groww holdings, paced a few orders a day.',
  evidence: 'An offline replay of the momentum and trend bands against Trend 20, outside the app.',
}

export const SECTOR_MODEL: Strategy = {
  name: 'Sector model',
  page: 'Sectors',
  path: '/sectors',
  cadence: 'Monthly research run',
  selection: 'Combine available factor scores to rank sectors. Compare the highest and lowest thirds.',
  output: 'Sector priorities for researching companies and building a proposed allocation.',
  evidence: 'Three- and six-month return spreads, from historical and forward tests.',
}

/** The order Backtesting compares them in. */
export const COMPARED: readonly Strategy[] = [FUND_PICKS, TREND_20, BOUGHT_MORE, SECTOR_MODEL]

/**
 * GPT-6.3 Astra's replay of the daily calls' signal, 1 Jun 2006 to 23 Nov 2026, on Trend 20's
 * cleaned pool and costs (`~/.cache/today-daily/astra/` on the VPS). The app does not store it.
 */
export const DAILY_BACKTEST = {
  from: 'June 2006',
  to: 'November 2026',
  cagr: '21.46',
  worstFall: '63.1',
  tradesAYear: 36,
  trend20Cagr: '20.05',
  trend20WorstFall: '75.0',
} as const

export const DAILY_BACKTEST_LIMITS =
  'One path, survivors only, no dividends: the edge is not proven. The pacing of a few orders a day, the cap on one sale order and the sizing are choices it did not test.'

export const HUB = {
  title: 'Strategies',
  description: 'Every tested strategy, with what it says now and the best its stored backtest has shown.',
  live: 'Live signals',
  backtest: 'Best backtest',
  fullPage: (strategy: Strategy) => `Open ${strategy.page}`,
  report: 'Compare them on Backtesting',
  survivors:
    'Only today’s Nifty 500 members are replayed through the past, so failed and departed companies are missing. The rule was chosen after looking at this history.',
  sectorSurvivors:
    'Every month reads today’s Nifty 500 members in their present sectors, so it flatters the past. It is a sanity check, not evidence of an edge.',
} as const

/** A month both a list and the Nifty 50 have a return for. */
interface Tested {
  month: string
  pct: string
  nifty: string
}

export function testedMonths(months: readonly FundBacktestMonth[], pick: (month: FundBacktestMonth) => FundSelectionResult): Tested[] {
  const tested: Tested[] = []
  for (const month of months) {
    const pct = pick(month).return_pct
    if (pct === null || month.nifty_pct === null) continue
    tested.push({ month: month.month, pct, nifty: month.nifty_pct })
  }
  return tested
}

export interface FundRecord {
  tested: number
  ahead: number
  /** The mean of the list's return less the Nifty 50's, percentage points, 2 places. */
  meanLead: string
  best: Tested
  worst: Tested
}

/** What the monthly tests add up to, or null before any month is tested. */
export function fundRecord(tested: readonly Tested[]): FundRecord | null {
  const [first] = tested
  if (first === undefined) return null
  let ahead = 0
  let lead = new Big(0)
  let best = first
  let worst = first
  for (const month of tested) {
    const gap = new Big(month.pct).minus(month.nifty)
    if (gap.gt(0)) ahead++
    lead = lead.plus(gap)
    if (gap.gt(new Big(best.pct).minus(best.nifty))) best = month
    if (gap.lt(new Big(worst.pct).minus(worst.nifty))) worst = month
  }
  return { tested: tested.length, ahead, meanLead: lead.div(tested.length).toFixed(2), best, worst }
}

export function aheadLine(name: string, record: FundRecord, months: number): string {
  const total = `${months} disclosure ${months === 1 ? 'month' : 'months'}`
  return `${name} beat the Nifty 50 in ${record.ahead} of the ${record.tested} months with a return for both, out of ${total} stored.`
}

export function yearsAheadLine(name: string, ahead: number, years: number): string {
  return `${name} finished ahead of the Nifty 50 in ${ahead} of ${years} calendar ${years === 1 ? 'year' : 'years'}.`
}
