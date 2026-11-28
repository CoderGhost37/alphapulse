import type { TrendCalmLeft, TrendCalmLeaver, TrendCalmOwn, TrendCalmReason } from '../api/trendcalm'
import { formatAboutInr, formatIstDate, formatPercent, formatRupees, formatShares } from '../lib/format'

/** Every sentence of the Trend 20 screen. Fund picks words its own in `pickSentences.ts`. */

export function ordinal(n: number): string {
  const tens = n % 100
  if (tens >= 11 && tens <= 13) return `${n}th`
  const suffix = ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[n % 10] ?? 'th'
  return `${n}${suffix}`
}

/** The words before a member's 12-month return. */
export function trendBefore(reason: TrendCalmReason): string {
  return `12 months to ${formatIstDate(reason.signal_date)}: `
}

/** The words after a member's 12-month return. */
export function trendAfter(reason: TrendCalmReason): string {
  if (reason.rank === null) return ` (no longer among the ${reason.universe_size} most traded)`
  return ` (${ordinal(reason.rank)} strongest trend of ${reason.universe_size})`
}

/** Why a stock left the list. */
export function leftWhy(leaver: Pick<TrendCalmLeaver, 'why' | 'rank' | 'keep_rank'>): string {
  if (leaver.why === 'universe' || leaver.rank === null) return 'It is no longer among the most traded stocks the rule picks from.'
  return `It fell to ${ordinal(leaver.rank)}, and stays only at ${ordinal(leaver.keep_rank)} or better.`
}

export function leavingOn(line: TrendCalmLeft): string {
  return `Leaves the list on ${formatIstDate(line.left_on)}, after joining on ${formatIstDate(line.since)}.`
}

export const KEPT_YOUNG = '; kept: it is under a year old and above its entry price, so it stays whatever its rank'

export const WARNINGS = [
  "Only today's Nifty 500 stocks: companies that collapsed are missing, which flatters a rule like this by several points a year.",
  'Prices cleaned by rule before use.',
  'No live record: this is a replay.',
] as const

export function leftWhen(line: TrendCalmLeft): string {
  return `Left the list on ${formatIstDate(line.left_on)}, after joining on ${formatIstDate(line.since)}.`
}

export const SELL_ALL = 'If you bought it for this rule, sell all of it.'
export const SHORT_TERM =
  'A sale in profit under a year after the buy is taxed at 20%. The app cannot read your own buy dates and prices for these shares right now, so check them in Groww first: if they are under a year old and above your buy price, keep them until they are over a year old.'

/**
 * What his own buy dates say about a stock that left: what to sell now, and what to keep until
 * it is long-term. Groww sells the oldest shares first, so the shares to sell now are his oldest.
 */
export function ownLines(own: TrendCalmOwn): string[] {
  const lines: string[] = []
  if (Number(own.sell_now) > 0) {
    lines.push(
      own.waits.length > 0
        ? `If you bought it for this rule, sell ${formatShares(own.sell_now)} now, your oldest: by your trades they are over a year old, or at or below what you paid.`
        : 'If you bought it for this rule, sell all of it: by your trades every share is over a year old, or at or below what you paid.',
    )
  }
  for (const wait of own.waits) {
    lines.push(
      `Keep the ${formatShares(wait.quantity)} bought on ${formatIstDate(wait.bought)} until ${formatIstDate(wait.long_term_from)}: they are above what you paid and under a year old, so a sale before then is taxed at 20%, and from then at 12.5%. Sell them then if the stock is still off the list.`,
    )
  }
  if (Number(own.behind) > 0) {
    lines.push(
      `Keep your other ${formatShares(own.behind)} for now too, though they are at or below what you paid: Groww sells your oldest shares first, so they can be sold only after the shares you are keeping that were bought before them or on the same day.`,
    )
  }
  return lines
}

export function fundStill(rank: number): string {
  return `Fund picks still lists it, at rank ${rank}.`
}

export function youHold(quantity: string): string {
  return `You hold ${formatShares(quantity)}.`
}

export const TRACKING_NOTE =
  'The app does not yet track which shares you buy for this rule. Fund picks counts every stock in your Groww account as its own, so shares bought here show there as extra.'

/** The warning beside the money: how far the replay's book fell at its worst. */
export function fallNote(fall: string): string {
  const size = formatPercent(fall.replace(/^-/, ''), { decimals: 0 })
  return `In the replay this book fell by ${size} at its worst, and nothing in the rule limits a fall. Give it only money you can leave alone for years.`
}

export function dueLine(trade: string): string {
  return `The review that trades on ${formatIstDate(trade)} is waiting for its prices.`
}

export function startThen(nextReview: string): string {
  return `The next review is on ${formatIstDate(nextReview)}. Start then.`
}

export function windowLine(review: string, ends: string): string {
  return `These are the orders for the review of ${formatIstDate(review)}, sized until ${formatIstDate(ends)}.`
}

export function openLine(trade: string, signal: string): string {
  return `The review of ${formatIstDate(trade)} is open: it was worked out from the closes of ${formatIstDate(signal)}, and its entry prices fill in once the prices of ${formatIstDate(trade)} are stored.`
}

export function staleInWindow(windowEnds: string): string {
  return `Groww's latest sync is older than the previous session, so the sizes are hidden. A fresh sync brings them back during this review, until ${formatIstDate(windowEnds)}.`
}

export function stalePrice(closeDate: string | null): string {
  return closeDate === null ? 'Price waiting' : `Price waiting: the last close is from ${formatIstDate(closeDate)}`
}

export function restatedLine(published: number, now: number): string {
  const version = published === now ? '' : ` It was published under rule version ${published}, and the rule is now version ${now}.`
  return `The fresh replay's list differs from the published one, because prices, sectors or the rule changed since. The published review stands.${version}`
}

export function waitingLine(trade: string, signal: string): string {
  return `The review that trades on ${formatIstDate(trade)} is waiting for the closes of ${formatIstDate(signal)}. It is published once they are stored.`
}

export function firstPublished(publishedOn: string, review: string): string {
  return `This list was first published here on ${formatIstDate(publishedOn)}, from the review of ${formatIstDate(review)}.`
}

export function upcomingLine(trade: string): string {
  return `The review that trades on ${formatIstDate(trade)} is out. Start on that day.`
}

export function expiredLine(until: string): string {
  return `These sizes were for the days to ${formatIstDate(until)}. The next sizes come with the next review.`
}

export const REFRESH_FAILED = 'What to do could not be read again, so the sizes are hidden until it can.'

const GROWW_WAITING: Record<string, string> = {
  no_groww_sync: 'Groww has not synced yet, so nothing is sized: the app cannot tell which of the 20 you hold.',
  stale_groww_sync: 'Groww last synced before the previous session, so nothing is sized until it syncs again.',
  incomplete_groww_sync: "Groww's last sync could not save every holding, so nothing is sized until it syncs again.",
}

export function growwWaiting(kind: string): string {
  return GROWW_WAITING[kind] ?? 'Groww has not synced your whole book since the previous session, so nothing is sized.'
}

export const CHART_NOTE =
  "The line is the book's marked value at each month end, after charges and the tax paid so far. The sold-and-taxed figure above is what selling everything on the last day would leave."

export function totalLine(amount: string, charges: string): string {
  return `About ${formatAboutInr(amount)} in all, with about ${formatRupees(charges)} of charges.`
}

export function fellTo(fall: string, amount: string, fellTo: string): string {
  const size = formatPercent(fall.replace(/^-/, ''), { decimals: 0 })
  return `A ${size} fall from its peak at the worst: ${formatRupees(amount)} at the peak would have become about ${formatAboutInr(fellTo)}.`
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']

export function monthPair(months: readonly number[]): string {
  return months.map((month) => MONTHS[month - 1] ?? String(month)).join(' and ')
}

