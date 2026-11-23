import Big from 'big.js'
import type { ActionKind, PickAction, PickPrice, PickSector, PicksCounts, PicksMonth, PicksPortfolio, Sizing } from '../api/picks'
import type { SectorStage } from '../api/sectors'
import {
  formatAboutInr,
  formatInr,
  formatIstDate,
  formatMonthName,
  formatRupees,
  formatShare,
  formatShares,
  formatZ,
  istDateOf,
} from '../lib/format'

// Every sentence Today shows about a suggestion, derived from the API's union of actions.
// Each function switches over the whole union, so a new action or sizing kind fails to compile.

export type ActionOf<K extends ActionKind> = Extract<PickAction, { action: K }>
type Standing = ActionOf<'buy'>['standing']

export const ACTION_TAG: Record<ActionKind, string> = {
  sell: 'Sell',
  trim: 'Trim',
  buy: 'Buy',
  add: 'Add',
  hold: 'Hold',
  keep: 'Keep',
}

/** The groups Today lists, in order. Hold and keep go in the quiet "No change needed" list. */
export const GROUPS = ['sell', 'trim', 'buy', 'add'] as const satisfies readonly ActionKind[]
export type GroupKind = (typeof GROUPS)[number]
export type QuietAction = ActionOf<Exclude<ActionKind, GroupKind>>

export function isQuiet(action: PickAction): action is QuietAction {
  return action.action === 'hold' || action.action === 'keep'
}

/** The "shares and value" cell: what to place, and roughly what it is worth. */
export interface OrderLine {
  lead: string
  note: string
}

export function orderLine(action: PickAction, portfolio: PicksPortfolio): OrderLine {
  switch (action.action) {
    case 'buy':
      return buySize(action.sizing, portfolio)
    case 'add':
    case 'trim':
      return { lead: formatShares(action.shares), note: `about ${formatAboutInr(action.amount)}` }
    case 'sell':
      return { lead: `All ${formatShares(action.shares)}`, note: heldValue(action.held.value) }
    case 'hold':
    case 'keep':
      return { lead: `You hold ${formatShares(action.held.quantity)}`, note: heldValue(action.held.value) }
  }
}

function buySize(sizing: Sizing, portfolio: PicksPortfolio): OrderLine {
  switch (sizing.kind) {
    case 'shares':
      return { lead: formatShares(sizing.shares), note: `about ${formatAboutInr(sizing.amount)}` }
    case 'below_one_share':
      return { lead: 'Less than one share', note: 'your target is below one share’s price' }
    case 'no_price':
      return { lead: 'No share count', note: 'no price on file yet' }
    case 'no_budget':
      return {
        lead: 'No share count',
        note: portfolio.holdings_as_of === null ? 'Groww holdings are not synced yet' : 'none of your holdings has a price yet',
      }
  }
}

function heldValue(value: string | null): string {
  return value === null ? 'no price on file yet' : `about ${formatAboutInr(value)}`
}

/** The "price to look for" sentence. */
export function priceSentence(action: PickAction): string {
  switch (action.action) {
    case 'buy':
    case 'add':
      return limitSentence(ACTION_TAG[action.action], action.price)
    case 'sell':
    case 'trim':
      return action.price === null
        ? `${ACTION_TAG[action.action]} at the market. No price on file yet.`
        : `${ACTION_TAG[action.action]} at the market, about ${formatRupees(action.price.close)}.`
    case 'hold':
    case 'keep':
      return 'No change needed.'
  }
}

function limitSentence(verb: string, price: PickPrice | null): string {
  if (price === null) return 'No price on file yet.'
  if (price.within_range === null || price.month_high === null) return `Last close ${formatRupees(price.close)}.`
  // Within a rupee of each other, whole rupees can show "now" above a limit it is under.
  const close = new Big(price.close).minus(price.month_high).abs().lt(1)
  const now = `Last close ${close ? formatInr(price.close) : formatRupees(price.close)}.`
  const limit = close ? formatInr(price.month_high) : formatRupees(price.month_high, { round: 'down' })
  return price.within_range ? `${verb} at up to ${limit}. ${now}` : `${now} Wait for ${limit} or lower.`
}

const STALE_AFTER_DAYS = 3

/** A warning when Groww's holdings are days old, so the share counts may be too. */
export function staleHoldingsNote(asOf: string, holdingsAsOf: string | null): string | null {
  if (holdingsAsOf === null) return null
  const days = (Date.parse(istDateOf(asOf)) - Date.parse(holdingsAsOf)) / 86_400_000
  return days > STALE_AFTER_DAYS
    ? `Groww last confirmed your holdings on ${formatIstDate(holdingsAsOf)}. The share counts below may be out of date.`
    : null
}

/** The Why paragraph, from the facts behind the action. */
export function whySentence(action: PickAction, month: PicksMonth): string {
  switch (action.action) {
    case 'buy':
      return `${standingText(action.standing, month)} ${target(action)} You hold 0%.`
    case 'add':
    case 'trim':
      return `${standingText(action.standing, month)} ${target(action)} You hold ${formatShare(action.current_weight_pct)}.`
    case 'hold':
      return `${standingText(action.standing, month)} ${holdReason(action)}`
    case 'keep':
      return `${standingText(action.standing, month)} It ranks between 26 and ${action.exit_rank}, so you keep it and do not add to it.`
    case 'sell': {
      const reason =
        action.standing === null
          ? `None of the ${month.schemes_read} schemes read for ${formatMonthName(month.month)} holds it, so your target is 0%.`
          : `${standingText(action.standing, month)} A stock is kept down to rank ${action.exit_rank}, so your target is 0%.`
      return action.current_weight_pct === null ? reason : `${reason} You hold ${formatShare(action.current_weight_pct)}.`
    }
  }
}

function standingText(standing: Standing, month: PicksMonth): string {
  const now = formatMonthName(month.month, { year: false })
  const before = month.previous_month === null ? null : formatMonthName(month.previous_month, { year: false })
  const rank =
    before === null
      ? `Rank ${standing.rank} in ${now}.`
      : standing.previous_rank === null
        ? `Rank ${standing.rank} in ${now}, not ranked in ${before}.`
        : `Rank ${standing.rank} in ${now}, ${standing.previous_rank} in ${before}.`
  const holders = `${standing.schemes} ${standing.schemes === 1 ? 'scheme holds' : 'schemes hold'} it.`
  if (before === null) return `${rank} ${holders}`
  const bought = standing.added + standing.increased
  const sold = standing.reduced + standing.removed
  return `${rank} ${holders} ${bought} bought more and ${sold} sold some.`
}

function target(action: ActionOf<'buy' | 'add' | 'trim'>): string {
  const share = formatShare(action.target_weight_pct)
  // Rounding alone moves a target by 0.01, so only a real gap means the cap held it down.
  return new Big(action.uncapped_weight_pct).minus(action.target_weight_pct).gt('0.02')
    ? `Target ${share} of your stocks, the most any one stock gets.`
    : `Target ${share} of your stocks.`
}

function holdReason(action: ActionOf<'hold'>): string {
  const goal = formatShare(action.target_weight_pct)
  const held = formatShare(action.current_weight_pct)
  switch (action.why) {
    case 'within_band':
      return `Target ${goal} of your stocks. You hold ${held}, close enough to leave as it is.`
    case 'under_one_share':
      return `Target ${goal} of your stocks. You hold ${held}, and the gap is smaller than one share.`
    case 'no_price':
      return `Target ${goal} of your stocks. With no price on file, what you hold cannot be compared with it yet.`
  }
}

const HOLD_NOTE: Record<ActionOf<'hold'>['why'], string> = {
  within_band: 'On target',
  under_one_share: 'Off by less than one share',
  no_price: 'No price on file yet',
}

/** The short note beside a stock in the "No change needed" list. */
export function quietNote(action: QuietAction): string {
  switch (action.action) {
    case 'hold':
      return HOLD_NOTE[action.why]
    case 'keep':
      return `Rank ${action.standing.rank}`
  }
}

/** The line under the price grid, saying what the prices are for. */
export function pricesNote(action: PickAction, month: PicksMonth): string {
  const name = formatMonthName(month.month, { year: false })
  switch (action.action) {
    case 'buy':
    case 'add':
      return action.price?.month_high == null
        ? `No ${name} prices are on file for this stock, so there is no price limit yet.`
        : `We use ${name}’s highest trade as your limit because the funds that bought more did so during that month.`
    case 'sell':
    case 'trim':
      return 'The market price may change before you place your order.'
    case 'hold':
    case 'keep':
      return 'Nothing to place for this stock this month.'
  }
}

const STAGE: Record<SectorStage, string> = {
  not_started: 'is not beating the Nifty 500',
  starting: 'trails the Nifty 500 but is catching up',
  just_started: 'started beating the Nifty 500 within the last 8 weeks',
  underway: 'has been beating the Nifty 500 for more than 8 weeks',
  fading: 'is ahead of the Nifty 500, but its lead is shrinking',
}

/** One plain sentence on the stock's sector, from its stage and composite score. */
export function sectorSentence(sector: PickSector): string {
  const stage = sector.stage === null ? 'has no trend reading yet' : STAGE[sector.stage]
  const score = sector.composite === null ? '' : ` Its score against other sectors is ${formatZ(sector.composite)}, where 0 is average.`
  return `${sector.name} ${stage}.${score}`
}

/** The one-line summary over the groups: the counts to act on in bold, then the rest. */
export function countSummary(counts: PicksCounts): { lead: string | null; rest: string } {
  const acts = GROUPS.filter((kind) => counts[kind] > 0).map((kind) => `${counts[kind]} to ${kind}`)
  const hold = counts.hold > 0 ? `${counts.hold} ${counts.hold === 1 ? 'needs' : 'need'} no change` : null
  const keep = counts.keep > 0 ? ` Keep ${counts.keep} more just outside the list.` : ''
  if (acts.length === 0) {
    return { lead: null, rest: `Nothing to buy or sell this month.${hold ? ` ${hold}.` : ''}${keep}` }
  }
  return { lead: acts.join(', '), rest: `${hold ? `, ${hold}` : ''}.${keep}` }
}

/**
 * What the sells and trims free against what the buys and adds cost. Holdings left alone
 * inside their band mean the two rarely match, so he is told the difference. Null when there
 * is nothing sized to place.
 */
export function cashSentence(actions: readonly PickAction[]): string | null {
  let frees = new Big(0)
  let costs = new Big(0)
  for (const action of actions) {
    switch (action.action) {
      case 'sell':
        frees = frees.plus(action.held.value ?? 0)
        break
      case 'trim':
        frees = frees.plus(action.amount)
        break
      case 'add':
        costs = costs.plus(action.amount)
        break
      case 'buy':
        if (action.sizing.kind === 'shares') costs = costs.plus(action.sizing.amount)
        break
      case 'hold':
      case 'keep':
        break
    }
  }
  if (frees.eq(0) && costs.eq(0)) return null
  const gap = costs.minus(frees)
  const tail = gap.gt(0)
    ? `so the full list needs about ${formatAboutInr(gap.toFixed(4))} of new money.`
    : `which leaves about ${formatAboutInr(gap.abs().toFixed(4))} unspent.`
  return `Selling and trimming frees about ${formatAboutInr(frees.toFixed(4))}. Buying and adding costs about ${formatAboutInr(costs.toFixed(4))}, ${tail}`
}

/** `Prices are closing prices from 20 Nov 2026.`, from the newest close behind any action. Null with no price. */
export function pricesLine(actions: readonly PickAction[]): string | null {
  const days = actions.flatMap((action) => (action.price === null ? [] : [action.price.close_date]))
  if (days.length === 0) return null
  return `Prices are closing prices from ${formatIstDate(days.reduce((newest, day) => (day > newest ? day : newest)))}.`
}

/** `October 2026 list from 472 of 480 fund schemes.` */
export function coverageLine(month: PicksMonth): string {
  return `${formatMonthName(month.month)} list from ${month.schemes_read} of ${month.schemes_expected} fund schemes.`
}
