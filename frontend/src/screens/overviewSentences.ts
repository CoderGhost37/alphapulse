import Big from 'big.js'
import type { MoneyKind, OverviewFresh, OverviewIndex } from '../api/overview'
import { formatIstDate, formatIstMonth, formatPercent, formatRupees } from '../lib/format'

/** Every sentence the Overview shows, one function per sentence. */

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

function abs(value: string): string {
  return new Big(value).abs().toString()
}

/** `Your holdings are worth ₹12,500. The same rupees in a Nifty 50 index fund would be worth ₹11,000. You are ₹1,500 ahead.` */
export function indexHeadline(index: OverviewIndex): string {
  if (index.value === null || index.twin_value === null || index.ahead === null) return ''
  const ahead = new Big(index.ahead)
  const standing = ahead.eq(0) ? 'You are level with it.' : `You are ${formatRupees(abs(index.ahead))} ${ahead.gt(0) ? 'ahead' : 'behind'}.`
  return `Your holdings are worth ${formatRupees(index.value)}. The same rupees in a Nifty 50 index fund would be worth ${formatRupees(index.twin_value)}. ${standing}`
}

export function indexSummary(index: OverviewIndex): string {
  const first = index.points[0]
  const last = index.points[index.points.length - 1]
  if (!first || !last) return ''
  return `The rupees you put in, net, and the same rupees in a Nifty 50 index fund at each month end from ${formatIstMonth(first.day)} to ${formatIstDate(last.day)}, when the index fund was worth ${formatRupees(last.twin)}. Your holdings are worth ${formatRupees(index.value)} today.`
}

export const INDEX_LEAVES_OUT = 'Dividends are left out on both sides, and an index fund’s small yearly cost is not taken off.'
export const ONE_POINT = 'Your own value is a single point for today: the app cannot yet replay your past holdings day by day, because old prices change after a split while past share counts do not.'

export function leftOutLine(count: number, value: string, unpriced: number): string | null {
  if (count === 0) return null
  const priced = unpriced > 0 ? `, ${unpriced} of them with no price yet` : ''
  return `Groww also lists ${count} ${count === 1 ? 'holding' : 'holdings'} with no lots yet, worth ${formatRupees(value)} at the latest stored closes${priced}. This card leaves ${count === 1 ? 'it' : 'them'} out.`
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

export const NOTHING_HELD = 'Nothing is held yet.'

export function heavyLine(sector: string, percent: string): string {
  return `${sector} is ${formatPercent(percent, { decimals: 1 })} of your stocks, more than a quarter.`
}

export const FUND_RULE = 'The 25 stocks India’s diversified equity funds hold most, each weighted by how much they hold.'
export const FUND_RECORD = 'Tracks the Nifty 50 closely; it has no long record.'
export const TREND_CALM_RULE = 'Twice a year, the 10 steadiest risers and the 10 calmest of the Nifty 500’s 100 most traded stocks.'
export const NOT_AVAILABLE = 'Not available yet.'

export function nextListLine(month: string, due: string): string {
  return `Next list: after the ${formatIstMonth(nextMonth(month))} files arrive, about ${formatIstDate(due)}.`
}

function nextMonth(month: string): string {
  const [year = 0, number = 1] = month.split('-').map(Number)
  const next = number === 12 ? `${year + 1}-01` : `${year}-${String(number + 1).padStart(2, '0')}`
  return `${next}-01`
}

export function nextReviewLine(day: string): string {
  return `Next review: ${formatIstDate(day)}.`
}

export function heldLine(held: number, size: number): string {
  return `You hold ${held} of its ${size}.`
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
  trades: 'Imported trades',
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
export function freshState(source: keyof typeof FRESH_SOURCES, fresh: OverviewFresh): string {
  if (fresh.day === null) return source === 'trades' ? 'No trades uploaded' : 'Not read yet'
  if (fresh.fresh) return 'Fresh'
  if (source === 'prices' && fresh.behind > 0) return `${fresh.behind} ${fresh.behind === 1 ? 'holding has' : 'holdings have'} an old or no price`
  if (source === 'trades' && fresh.behind > 0) return `${fresh.behind} ${fresh.behind === 1 ? 'holding does' : 'holdings do'} not match the trades`
  if (source === 'fund_list') return 'A newer month is due'
  return fresh.age_days === null ? 'Old' : daysOld(fresh.age_days)
}

function listed(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}
