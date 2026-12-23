import type { TrendCalmLeft, TrendCalmLeaver, TrendCalmOil, TrendCalmOwn, TrendCalmPool, TrendCalmReason } from '../api/trendcalm'
import { formatAboutInr, formatIstDate, formatMonthName, formatPercent, formatRatio, formatRupees, formatShares } from '../lib/format'

/** Every sentence of the Trend 20 screen, which shows each trend rule. Fund picks words its own in `pickSentences.ts`. */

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

/** The words after a member's 12-month return. `pool` is the stocks its rule picks from. */
export function trendAfter(reason: TrendCalmReason, pool: TrendCalmPool): string {
  if (reason.rank === null) return ` (no longer among the ${pool.words})`
  return ` (${ordinal(reason.rank)} strongest trend of ${reason.universe_size})`
}

/** Why a stock left the list. `pool` is the stocks its rule picks from. */
export function leftWhy(leaver: Pick<TrendCalmLeaver, 'why' | 'rank' | 'keep_rank'>, pool: TrendCalmPool): string {
  if (leaver.why === 'above' && pool.above !== null) return `It rose into the ${pool.above}, above the stocks the rule picks from.`
  if (leaver.rank === null) return `It is no longer among the ${pool.words} stocks the rule picks from.`
  return `It fell to ${ordinal(leaver.rank)}, and stays only at ${ordinal(leaver.keep_rank)} or better.`
}

/** The mark on a stock that the other trend rule holds too. It changes no advice. */
export function alsoIn(name: string): string {
  return `Also in ${name}`
}

// ---------------------------------------------------------------- the oil note

/** The ratio from which the research's cap applied. No rule reads it. */
const OIL_CAP = 1.2

export const OIL_TITLE = 'Oil against a year earlier'

const OIL_AT_CAP =
  "The research looked at a cap at 1.20 or above: at such reviews Trend 20 bought only until it held 10 stocks, sold nothing for it, and left the open slots in cash. In the research replay that cut the 2008 fall from about 69% to about 55%, all of it from November 2007 and May 2008. It gave no protection in 2020, and outside 2007-08 it cost about 0.6 points a year. This changes nothing in Trend 20's rule."
const OIL_BELOW_CAP = "The research looked at a cap at 1.20 or above. This changes nothing in Trend 20's rule."
const OIL_MISSING = 'Oil comparison unavailable: FRED has not published both series for a month and the year before.'

/** A barrel of Brent in rupees against a year earlier, and what the research found. A fact beside the rule, never advice. */
export function oilLines(oil: TrendCalmOil | null): string[] {
  if (oil === null) return [OIL_MISSING]
  return [
    `Brent in rupees, ${formatMonthName(oil.month)} average: ${formatRatio(String(oil.ratio), 2)} times ${formatMonthName(oil.year_before)} (FRED).`,
    oil.ratio >= OIL_CAP ? OIL_AT_CAP : OIL_BELOW_CAP,
  ]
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


// ---------------------------------------------------------------- Trend 20 Today

export const TODAY_TITLE = 'Trend 20 Today'

export const TODAY_DESCRIPTION =
  'What the monthly Fund picks plan would ask of you if it acted on the Trend 20 rule, set beside that plan. On this page, Today means that plan, not the daily calls Today now shows.'

export const PREVIEW_ONLY =
  'A preview to compare with the Fund picks plan. Nothing here is stored or ticked: the plan and the Telegram digest still follow Fund picks.'

export function reviewTitle(review: string, sizing: boolean): string {
  return sizing ? `Orders for the review of ${formatIstDate(review)}` : `The review of ${formatIstDate(review)}`
}

export function sizedUntilLine(until: string): string {
  return `Sized until ${formatIstDate(until)}`
}

export function nextReviewLine(next: string): string {
  return `Next review ${formatIstDate(next)}`
}

export function growwSyncLine(asOf: string | null): string {
  return asOf === null ? 'Groww has not synced yet' : `Groww synced on ${formatIstDate(asOf)}`
}

export function slotLine(slot: string): string {
  return `Each of the 20 gets a twentieth: ${formatRupees(slot)} a stock.`
}

export const BUDGET_SHARED = 'Set on the Trend 20 page. Both pages use the same amount in this browser.'

export const TODAY_STEPS = {
  sell: {
    title: 'What left the list',
    lead: 'Stocks that left the rule’s 20 and that you hold. Sell only the shares you bought for this rule, when each row says.',
  },
  buy: {
    title: 'Buy the new members',
    lead: 'A twentieth of your money in each of the 20 that you do not hold. Place them at the market.',
  },
  later: {
    title: 'Buy at the review',
    lead: 'Shares are sized only in the 30 days after a review, once Groww has synced your whole book.',
  },
} as const

export const NOT_SIZED = 'Not sized yet'

/** The tag of a stock that left whose every share he keeps until it is long-term. */
export const WAIT_TAG = 'Wait'

export function buyLead(shares: number): string {
  return `Buy ${formatShares(shares)}`
}

export function buyNote(amount: string | null, close: string | null, closeDate: string | null): string {
  return `about ${formatAboutInr(amount)} at ${formatRupees(close)}, the close of ${formatIstDate(closeDate)}`
}

export const ABOVE_SLOT = 'One share costs more than a slot'
export const NO_PRICE = 'No price yet'

function listed(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

export function bothLine(both: number, total: number): string {
  return `${both} of the rule’s ${total} ${both === 1 ? 'is' : 'are'} also on Today’s fund list.`
}

export function heldTodaySells(names: readonly string[]): string {
  return `Trend 20 holds, Today sells or trims: ${listed(names)}.`
}

export function heldTodayBuys(names: readonly string[]): string {
  return `Trend 20 holds as it is, Today buys more: ${listed(names)}.`
}

export function heldTodaySilent(names: readonly string[]): string {
  return `Trend 20 holds, Today names no action: ${listed(names)}.`
}

export function soldTodayKeeps(names: readonly string[]): string {
  return `Trend 20 says sell, Today keeps: ${listed(names)}.`
}

export function soldTodayBuys(names: readonly string[]): string {
  return `Trend 20 says sell, Today buys more: ${listed(names)}.`
}

export function soldTodaySilent(names: readonly string[]): string {
  return `Trend 20 says sell, Today names no action: ${listed(names)}.`
}

export function leavingTodayKeeps(names: readonly string[]): string {
  return `Trend 20 sells at its coming review, Today does not: ${listed(names)}.`
}

export function waitsTodaySells(names: readonly string[]): string {
  return `Trend 20 keeps them until they are long-term, Today sells or trims: ${listed(names)}.`
}

export function waitsTodayBuys(names: readonly string[]): string {
  return `Trend 20 keeps them only until they are long-term, Today buys more: ${listed(names)}.`
}

export function waitsTodaySilent(names: readonly string[]): string {
  return `Trend 20 keeps them only until they are long-term, Today names no action: ${listed(names)}.`
}

export function soldTodayTrims(names: readonly string[]): string {
  return `Trend 20 says sell every share, Today only trims: ${listed(names)}.`
}

export function leavingTodayTrims(names: readonly string[]): string {
  return `Trend 20 sells every share at its coming review, Today only trims: ${listed(names)}.`
}

export function partTodaySells(names: readonly string[]): string {
  return `Trend 20 sells some shares now and keeps the rest until they are long-term, Today sells or trims: ${listed(names)}.`
}

export function boughtHereNotThere(names: readonly string[]): string {
  return `Trend 20 buys, Today does not: ${listed(names)}.`
}

export function listedHereNotThere(names: readonly string[]): string {
  return `On Trend 20’s list and not on Today’s: ${listed(names)}.`
}

export function outsideRule(names: readonly string[]): string {
  return `Trend 20 says nothing of the ${names.length === 1 ? 'other stock' : `other ${names.length} stocks`} you hold: ${listed(names)}.`
}

export const NO_FUND_LIST = 'Today has no fund list yet, so there is nothing to set beside it.'
export const FUND_LIST_FAILED = 'Today could not be read, so the two cannot be set side by side.'
export const REREAD_NEEDED = 'What to do needs reading again, so the two are not compared on what you hold.'
export const AGREE_ON_RULE = 'On the rule’s stocks you hold, Today and Trend 20 agree.'
export const BOOK_UNKNOWN = 'Groww has not synced your whole book since the previous session, so the two are not compared on what you hold.'

export function quietHeld(quantity: string): string {
  return `${youHold(quantity)} Still in the 20.`
}

export const QUIET_NONE = 'You hold none.'

export const TODAY_WORDS = [
  { word: 'Review', meaning: 'One of the rule’s twice-yearly changes of its 20 stocks, named by the session its orders are placed on.' },
  { word: 'Slot', meaning: 'A twentieth of the money you give the rule. Each member you do not hold gets one.' },
  { word: 'Left the list', meaning: 'A stock that fell out of the 20 at a review. Sell the shares you bought for this rule.' },
  { word: 'Today', meaning: 'On this page, the monthly Fund picks plan that Today showed until December 2026. The first page now shows the daily calls instead.' },
] as const
