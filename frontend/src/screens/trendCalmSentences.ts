import type { Sleeve, TrendCalmLeft, TrendCalmLeaver, TrendCalmReason } from '../api/trendcalm'
import { formatAboutInr, formatIstDate, formatRupees } from '../lib/format'

/** Every sentence of the Trend and Calm screen. Fund picks words its own in `pickSentences.ts`. */

export function sleeveName(sleeve: Sleeve): string {
  return sleeve === 'trend' ? 'Trend' : 'Calm'
}

export function ordinal(n: number): string {
  const tens = n % 100
  if (tens >= 11 && tens <= 13) return `${n}th`
  const suffix = ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[n % 10] ?? 'th'
  return `${n}${suffix}`
}

/** Why the rule holds a member, after its 12-month return for a trend member. */
export function trendReason(reason: TrendCalmReason): string {
  return ` in a year with steady moves: ${ordinal(reason.trend_rank ?? 0)} strongest trend of ${reason.universe_size}`
}

export function calmReason(reason: TrendCalmReason): string {
  const rank = reason.calm_rank ?? 0
  return rank <= 10
    ? `Among the 10 calmest of ${reason.universe_size} for a year`
    : `The ${ordinal(rank)} calmest of ${reason.universe_size} for a year`
}

/** Why a stock left the list, and when. */
export function leftWhy(leaver: Pick<TrendCalmLeaver, 'why' | 'rank' | 'keep_rank' | 'sleeve'>): string {
  if (leaver.why === 'universe' || leaver.rank === null) return 'It is no longer among the 100 most traded stocks the rule picks from.'
  return `It fell to ${ordinal(leaver.rank)} in ${sleeveName(leaver.sleeve)}, and stays only at ${ordinal(leaver.keep_rank)} or better.`
}

export function leftWhen(line: TrendCalmLeft): string {
  return `Left the list on ${formatIstDate(line.left_on)}, after joining ${sleeveName(line.sleeve)} on ${formatIstDate(line.since)}.`
}

export const SELL_ALL = 'If you bought it for this rule, sell all of it.'
export const SHORT_TERM =
  'A sale in profit under a year after the buy is taxed at 20%. The app does not know the date you bought it for this rule, so check it in Groww first.'

export function fundStill(rank: number): string {
  return `Fund picks still lists it, at rank ${rank}.`
}

export function youHold(quantity: string): string {
  return `You hold ${quantity} ${quantity === '1' ? 'share' : 'shares'}.`
}

export const TRACKING_NOTE =
  'The app does not yet track which shares you buy for this rule. Fund picks counts every stock in your Groww account as its own, so shares bought here show there as extra.'

export const INDEX_FUND_NOTE =
  'An index fund pays no tax when it changes the stocks inside it, so many investors keep most of their money in one and give a rule like this a fixed part.'

export const NO_EFFORT =
  "Index funds that follow NSE's momentum and low-volatility indices do much the same with no effort, and pay no tax when they change stocks. An index fund suits most of your money."

export function startThen(nextReview: string): string {
  return `The next review is on ${formatIstDate(nextReview)}. Start then.`
}

export function windowLine(review: string, ends: string): string {
  return `These are the orders for the review of ${formatIstDate(review)}, sized until ${formatIstDate(ends)}.`
}

export function openLine(trade: string, signal: string): string {
  return `The review of ${formatIstDate(trade)} is open: it was worked out from the closes of ${formatIstDate(signal)}, and its entry prices fill in once the closes of ${formatIstDate(trade)} arrive.`
}

export const RESTATED =
  'Some old prices have changed since the latest review was published, and a fresh walk of the rule now picks differently. The published review stands.'

export function totalLine(amount: string, charges: string): string {
  return `About ${formatAboutInr(amount)} in all, with about ${formatRupees(charges)} of charges.`
}

export function fellTo(amount: string, fellTo: string): string {
  return `${formatRupees(amount)} would have fallen to about ${formatAboutInr(fellTo)} at the worst point.`
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

export function monthPair(months: readonly number[]): string {
  return months.map((month) => MONTHS[month - 1] ?? String(month)).join(' and ')
}

export const NO_GROWW = 'Groww has not synced yet, so the app cannot tell which of the 20 you hold.'
