import Big from 'big.js'
import type { MoneyKind, OverviewFresh, OverviewIndex, OverviewTrendCalmRule } from '../api/overview'
import { formatIstDate, formatIstMonth, formatPercent, formatQuantity, formatRupees } from '../lib/format'

/** Every sentence the Overview shows, one function per sentence. */

/** The Overview's fixed words: titles, the line under each title, labels and links. */
export const WORDS = {
  page: 'Overview',
  loading: 'Loading the overview.',
  noHoldings: 'No holdings yet',
  noHoldingsBody: 'Once Groww syncs your holdings or your trades are uploaded, these cards fill in.',
  rules: 'The two rules',
  noPlan: 'No plan is built for this month yet.',
  nextSteps: 'Next steps',
  nextStepsAbout: 'The first steps of this month’s fund picks plan that are not done yet.',
  fullPlan: 'See the full plan',
  inAll: 'in all',
  refreshingSteps: 'Refreshing the steps, so none shows that you may have placed already.',
  stepsUnrefreshed: 'The steps could not be refreshed. Today shows the current plan.',
  index: 'Your money against an index fund',
  putIn: 'Put in, net',
  indexLine: 'Nifty 50, no dividends',
  compares: 'What this compares',
  seeHoldings: 'See holdings',
  allowance: 'This year’s tax-free allowance',
  allowanceAbout: 'Long-term gains on shares and equity funds are tax-free up to this much each tax year.',
  allowanceUnread: 'The allowance could not be read.',
  allowanceUsed: 'Allowance used',
  soon: 'Turns long-term soon',
  lotsUnread: 'The lots could not be read.',
  tax: 'Portfolio, Tax',
  where: 'Where your money is',
  whereAbout: 'Everything the app knows you hold, by kind.',
  sectors: 'Your stocks by sector',
  sectorsAbout: 'Each sector’s share of your stock value, largest first.',
  largest: 'Largest holdings',
  largestAbout: 'Your ten largest holdings, their share of everything you hold, and each one’s gain.',
  noLots: 'No lots yet',
  noGain: 'No gain shown',
  ruleWhat: 'What it is',
  ruleNext: 'When it next acts',
  ruleHeld: 'What you hold',
  ruleRecord: 'Its record',
  fundPicks: 'Fund picks',
  seeFundPicks: 'See Fund picks',
  trendCalm: 'Trend & Calm',
  seeTrendCalm: 'See Trend & Calm',
  nifty: 'Nifty 50',
  fresh: 'Is the data fresh?',
  freshAbout: 'When each source the cards read was last brought in.',
  system: 'Settings, System',
} as const

/** `Your holdings, 25 Nov 2026`: his value's point on the index chart. */
export function holdingsMarkName(day: string | null): string {
  return `Your holdings, ${formatIstDate(day)}`
}

/** What the ring shows, for screen readers. */
export function ringSummary(slices: readonly { kind: MoneyKind; value: string; percent: string }[]): string {
  return `Where your money is: ${slices.map((slice) => `${KIND_LABEL[slice.kind]} ${formatRupees(slice.value)}, ${formatPercent(slice.percent, { decimals: 1 })}`).join('; ')}.`
}

/** What the Trend & Calm record chart shows, for screen readers. */
export function recordSummary(first: string, last: string): string {
  return `The rule's replayed book and the Nifty 50, month by month from ${formatIstMonth(first)} to ${formatIstMonth(last)}.`
}

export const KIND_LABEL: Record<MoneyKind, string> = {
  fund_list: 'Stocks on the fund list',
  trend_calm: 'Stocks on the Trend & Calm list',
  both: 'Stocks on both lists',
  other_stock: 'Other stocks',
  mutual_fund: 'Mutual funds',
  gold_silver: 'Gold and silver ETFs',
}

/** Each kind's chart colour, 1 to 8, so a kind looks the same whichever kinds he holds. */
export const KIND_COLOUR: Record<MoneyKind, number> = {
  fund_list: 1,
  trend_calm: 2,
  both: 8,
  other_stock: 3,
  mutual_fund: 4,
  gold_silver: 7,
}

export function asOfLine(day: string): string {
  return `Your book at a glance, from the data stored up to ${formatIstDate(day)}.`
}

export function stepsLeftLine(left: number, total: number): string {
  return `${left} of ${total} ${total === 1 ? 'step' : 'steps'} left`
}

export const NO_FUND_LIST = 'No fund list is stored yet, so there is no plan.'
export const ALL_DONE = 'Every step of this month’s plan is done.'
export const CHECK_ON_TODAY = 'Check this step on Today'

function abs(value: string): string {
  return new Big(value).abs().toString()
}

const INDEX = 'the Nifty 50 index, without its dividends,'

/**
 * `Your holdings are worth ₹12,500. The same rupees in the Nifty 50 index, without its dividends,
 * would be worth ₹11,000. You are ₹1,500 ahead.` When he took out more than the index would have
 * held, both sides count what they paid out, so neither is ever worth less than nothing.
 */
export function indexHeadline(index: OverviewIndex): string {
  const { value, twin_value: twin, ahead, taken_out: out, twin_paid_out: paid, twin_short: short } = index
  if (value === null || twin === null || ahead === null || out === null || paid === null || short === null) return ''
  const gap = new Big(ahead)
  const standing = gap.eq(0) ? 'you are level with it' : `you are ${formatRupees(abs(ahead))} ${gap.gt(0) ? 'ahead' : 'behind'}`
  if (new Big(short).eq(0)) {
    return `Your holdings are worth ${formatRupees(value)}. The same rupees in ${INDEX} would be worth ${formatRupees(twin)}. ${capital(standing)}.`
  }
  const mine = new Big(value).plus(out).toString()
  const theirs = new Big(twin).plus(paid).toString()
  return `Counting what you took out, you have ${formatRupees(mine)} (${formatRupees(value)} held and ${formatRupees(out)} taken out); the same rupees in ${INDEX} would have ${formatRupees(theirs)} (${formatRupees(twin)} held and ${formatRupees(paid)} paid out), so ${standing}.`
}

/** Why the twin paid out less than he took out. Null when it never ran short. */
export function shortLine(index: OverviewIndex): string | null {
  if (index.twin_short === null || index.twin_short_since === null || index.taken_out === null || index.twin_paid_out === null) return null
  if (new Big(index.twin_short).eq(0)) return null
  return `From ${formatIstDate(index.twin_short_since)} you took out more than the index would have held, so it pays out only ${formatRupees(index.twin_paid_out)} of the ${formatRupees(index.taken_out)} you took out.`
}

/** `Your prices up to 19 Nov 2026 · the index's close of 19 Nov 2026`, or one date when every price shares the index's. */
export function indexDatesLine(index: OverviewIndex): string | null {
  if (index.value_as_of === null || index.twin_as_of === null) return null
  const everyPrice = index.value_from === null || index.value_from === index.value_as_of
  if (everyPrice && index.value_as_of === index.twin_as_of) return `Both at the closes of ${formatIstDate(index.twin_as_of)}`
  return `Your prices up to ${formatIstDate(index.value_as_of)} · the index’s close of ${formatIstDate(index.twin_as_of)}`
}

/** Under the chart when the twin ran short: the chart shows only what is held, so his point and the headline can seem to disagree. */
export function chartShortLine(index: OverviewIndex): string | null {
  if (index.twin_short === null || index.taken_out === null || index.twin_paid_out === null) return null
  if (new Big(index.twin_short).eq(0)) return null
  return `The chart shows only what is held. The headline also counts the ${formatRupees(index.taken_out)} you took out and the ${formatRupees(index.twin_paid_out)} the index paid out.`
}

/** `TCS is priced at the close of 5 Nov 2026, 14 days before the newest price.` One per holding. */
export function stalePriceLines(index: OverviewIndex): string[] {
  const newest = index.value_as_of
  if (newest === null) return []
  return index.stale_prices.map((stale) => {
    const days = Math.round((Date.parse(newest) - Date.parse(stale.day)) / 86_400_000)
    return `${stale.label} is priced at ${formatIstDate(stale.day)}, ${days} days before the newest price, so its value may be out of date.`
  })
}

function capital(text: string): string {
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`
}

export function indexSummary(index: OverviewIndex): string {
  const first = index.points[0]
  const last = index.points[index.points.length - 1]
  if (!first || !last) return ''
  return `The rupees you put in, net, and the same rupees in ${INDEX} at each month end from ${formatIstMonth(first.day)} to ${formatIstDate(last.day)}, when the index was worth ${formatRupees(last.twin)}. Your holdings are worth ${formatRupees(index.value)}.`
}

export const INDEX_ABOUT = 'The same rupees, on the same days, in the Nifty 50 index without its dividends.'
export const INDEX_DETAIL =
  'A real index fund would be a little ahead of this line, by its dividends less its small cost. Your side counts the stocks, mutual funds and gold and silver ETFs whose trades are in the ledger. Cash dividends you received are not counted, while a mutual fund’s NAV includes its own.'
export const ONE_POINT = 'Your value is one point, for today: past holdings cannot yet be replayed day by day, as old prices change after a split and old share counts do not.'
export const GAIN_LABEL = 'Gain since your first trade, sold and held'
export const TWIN_GAIN_LABEL = 'The index’s gain'

type Doubtful = { label: string; doubt: 'split_pending' | 'count_differs' | 'ledger' | null; valued: boolean }

const DOUBTS = {
  split_pending: (names: string) => `A split or bonus of ${names} waits to be confirmed`,
  count_differs: (names: string) => `Groww’s count of ${names} differs from your imported trades`,
  ledger: (names: string) => `The ledger of ${names} does not add up`,
} as const

/**
 * Why a card values some holdings at Groww's count, or leaves them out: one sentence for each
 * reason and outcome, naming the holdings.
 */
export function unvouchedLines(items: readonly Doubtful[], lots: boolean): string[] {
  const lines: string[] = []
  for (const doubt of ['split_pending', 'count_differs', 'ledger'] as const) {
    for (const valued of [true, false]) {
      const names = items.filter((item) => (item.doubt ?? 'ledger') === doubt && item.valued === valued).map((item) => item.label)
      if (names.length === 0) continue
      const many = names.length > 1
      const outcome = lots
        ? `so ${many ? 'their' : 'its'} lots are left out of this list`
        : valued
          ? `so ${many ? 'they are' : 'it is'} valued at Groww’s count with no gain`
          : `so ${many ? 'their values are' : 'its value is'} not shown and left out here`
      lines.push(`${DOUBTS[doubt](listed(names))}, ${outcome}.`)
    }
  }
  return lines
}

export function fixLink(fix: 'portfolio' | 'alerts'): { to: string; text: string } {
  return fix === 'portfolio' ? { to: '/portfolio', text: 'Put it right on Portfolio' } : { to: '/alerts', text: 'Confirm it in Alerts' }
}

export function leftOutLine(count: number, value: string, unpriced: number): string | null {
  if (count === 0) return null
  const priced = unpriced > 0 ? `, ${unpriced} with no price yet` : ''
  return `Groww also lists ${count} ${count === 1 ? 'holding' : 'holdings'} with no lots yet, worth ${formatRupees(value)}${priced}; this card leaves ${count === 1 ? 'it' : 'them'} out.`
}

export function allowanceLine(used: string, allowance: string, left: string): string {
  return `${formatRupees(used)} of ${formatRupees(allowance)} used · ${formatRupees(left)} left`
}

export function aboveLine(above: string): string | null {
  return new Big(above).gt(0) ? `${formatRupees(above)} of long-term gains are above the allowance and taxed.` : null
}

export function allowanceAbout(year: number | null): string {
  const named = year === null ? 'this tax year' : `FY ${year}-${String((year + 1) % 100).padStart(2, '0')}`
  return `It counts the long-term gains on shares and equity funds you have sold in ${named}, after losses are set off. Above it, those gains are taxed.`
}

export function missingSalesLine(count: number): string | null {
  if (count === 0) return null
  return `Groww shows ${count === 1 ? 'a sale' : `${count} sales`} that ${count === 1 ? 'is' : 'are'} not in your imported trades. The used figure leaves ${count === 1 ? 'it' : 'them'} out and may be too low.`
}

export function unknownLotsLine(count: number): string | null {
  if (count === 0) return null
  return `${count} equity ${count === 1 ? 'lot has' : 'lots have'} no tax term yet, so ${count === 1 ? 'it is' : 'they are'} not in this list.`
}

/** `12.345 units`, for a mutual fund lot. */
export function formatUnits(quantity: string): string {
  return `${formatQuantity(quantity)} ${new Big(quantity).eq(1) ? 'unit' : 'units'}`
}

export const NOTHING_SOON = 'No lot at a gain turns long-term in the next 60 days.'

export function soonLine(name: string, shares: string): string {
  return `${name}, ${shares}`
}

export function cashLine(cash: string, on: string): string {
  return `Cash in Groww, as you stated it on ${formatIstDate(on)}: ${formatRupees(cash)}. It sits outside the ring, because Groww’s holdings read has no cash.`
}

export function unpricedLine(names: readonly string[]): string | null {
  if (names.length === 0) return null
  return `No price is stored yet for ${listed(names)}, so ${names.length === 1 ? 'it is' : 'they are'} left out.`
}

export function unknownListsLine(fundList: boolean, trendCalm: boolean): string | null {
  const missing = [fundList ? null : 'fund list', trendCalm ? null : 'Trend & Calm list'].filter((name) => name !== null)
  if (missing.length === 0) return null
  return `The ${missing.join(' and the ')} ${missing.length === 1 ? 'is' : 'are'} not stored yet, so ${missing.length === 1 ? 'its' : 'their'} stocks count as other stocks.`
}

export const CASH_UNKNOWN = 'The plan could not be read, so any cash you stated in Groww is not shown.'

/** `The fund list could not be read, so its stocks count as other stocks.` Null when both were read. */
export function unreadableListsLine(fundList: boolean, trendCalm: boolean): string | null {
  const failed = [fundList ? 'fund list' : null, trendCalm ? 'Trend & Calm list' : null].filter((name) => name !== null)
  if (failed.length === 0) return null
  return `The ${failed.join(' and the ')} could not be read, so ${failed.length === 1 ? 'its' : 'their'} stocks count as other stocks.`
}

export const NOTHING_HELD = 'Nothing is held yet.'
export const NO_STOCKS = 'You hold no stocks, only funds and ETFs.'

/** `Shares are of your priced stocks: 2 have no price yet.` Null when all are priced. */
export function pricedOnlyLine(what: 'stocks' | 'holdings', unpriced: number): string | null {
  if (unpriced === 0) return null
  return `Shares are of your priced ${what}: ${unpriced} ${unpriced === 1 ? 'has' : 'have'} no price yet.`
}

export function heavyLine(sector: string, percent: string): string {
  return `${sector} is ${formatPercent(percent, { decimals: 1 })} of your stocks, more than a quarter.`
}

export const FUND_RULE = 'The 25 stocks India’s diversified equity funds hold most, each weighted by how much they hold.'
export const FUND_RECORD = 'Tracks the Nifty 50 closely; it has no long record.'
export const TREND_CALM_RULE = 'Twice a year, the 10 steadiest risers and the 10 calmest of the Nifty 500’s 100 most traded stocks.'
export const NOT_AVAILABLE = 'Not available yet.'

export function nextListLine(month: string, due: string, asOf: string): string {
  const files = `the ${formatIstMonth(nextMonth(month))} files`
  return due < asOf ? `Next list: ${files} have been due since ${formatIstDate(due)}.` : `Next list: after ${files} arrive, about ${formatIstDate(due)}.`
}

function nextMonth(month: string): string {
  const [year = 0, number = 1] = month.split('-').map(Number)
  const next = number === 12 ? `${year + 1}-01` : `${year}-${String(number + 1).padStart(2, '0')}`
  return `${next}-01`
}

export function nextReviewLine(day: string): string {
  return `Next review: ${formatIstDate(day)}.`
}

/** When the Trend and Calm rule next acts: a review waiting for its closes, one open now, or the next one. */
export function trendCalmNextLine(rule: OverviewTrendCalmRule): string | null {
  if (rule.waiting !== null) {
    return `The review that trades on ${formatIstDate(rule.waiting.trade_date)} is waiting for the closes of ${formatIstDate(rule.waiting.prices_of)}.`
  }
  if (rule.review_open && rule.latest_trade !== null) {
    return `The review of ${formatIstDate(rule.latest_trade)} is open: its entry prices fill in once its prices are stored.`
  }
  return rule.next_trade === null ? null : nextReviewLine(rule.next_trade)
}

/** `Followed here since the review of 1 Jun 2026.` Null before any review is stored. */
export function trendCalmStartedLine(started: string | null): string | null {
  return started === null ? null : `Followed here since the review of ${formatIstDate(started)}.`
}

export function heldLine(held: number | null, size: number): string {
  return held === null ? 'Not available: your holdings could not be read.' : `You hold ${held} of its ${size}.`
}

export function trendCalmRecordLine(rule: string | null, nifty: string | null, ruleFall: string | null, niftyFall: string | null): string {
  if (rule === null || nifty === null) return 'The stored record has no whole-period return.'
  const falls = ruleFall !== null && niftyFall !== null ? `, worst fall ${formatPercent(abs(ruleFall), { decimals: 1 })} against ${formatPercent(abs(niftyFall), { decimals: 1 })}` : ''
  return `Replayed: ${formatPercent(rule)} a year after charges and tax, against ${formatPercent(nifty)} for the Nifty 50${falls}.`
}

export const FRESH_SOURCES = {
  groww: 'Groww holdings',
  prices: 'Stock prices',
  fund_list: 'Fund list',
  trades: 'Trades through',
} as const

function daysOld(days: number): string {
  return days === 0 ? 'today' : `${days} ${days === 1 ? 'day' : 'days'} old`
}

/** The date a source is from, as its row shows it. */
export function freshDay(source: keyof typeof FRESH_SOURCES, fresh: OverviewFresh): string {
  if (fresh.day === null) return 'None yet'
  return source === 'fund_list' ? formatIstMonth(fresh.day) : formatIstDate(fresh.day)
}

/** `Fresh`, or how far behind a source is, in plain words. */
export function freshState(source: keyof typeof FRESH_SOURCES, fresh: OverviewFresh, growwDay: string | null = null): string {
  if (fresh.day === null) return source === 'trades' ? 'No trades uploaded' : 'Not read yet'
  // Equal counts cannot prove that no trade is missing, so the row says only what matched.
  if (fresh.fresh && source === 'trades') return growwDay === null ? 'Quantities match Groww’s snapshot' : `Quantities match Groww’s snapshot of ${formatIstDate(growwDay)}`
  if (fresh.fresh) return 'Fresh'
  if (source === 'prices' && fresh.behind > 0) return `${fresh.behind} ${fresh.behind === 1 ? 'holding has' : 'holdings have'} an old or no price`
  if (source === 'trades' && fresh.behind > 0) return `${fresh.behind} ${fresh.behind === 1 ? 'holding does' : 'holdings do'} not match the trades`
  if (source === 'fund_list') return 'A newer month is due'
  return fresh.age_days === null ? 'Old' : daysOld(fresh.age_days)
}

function listed(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}
