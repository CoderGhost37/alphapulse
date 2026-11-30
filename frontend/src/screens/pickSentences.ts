import Big from 'big.js'
import type { ActionKind, PickAction, PickSector, PickStep, PicksCounts, PicksMonth, PicksPlan, PicksPortfolio, PlanRebuildRefused, PlanWaiting, Sizing } from '../api/picks'
import type { SectorStage } from '../api/sectors'
import { formatAboutInr, formatAsOf, formatInr, formatIstDate, formatIstDateTime, formatMonthName, formatQuantity, formatRupees, formatShare, formatShares, istDateOf } from '../lib/format'

// Every sentence Today shows about a suggestion or the plan, derived from the API's union of
// actions. Each function switches over the whole union, so a new action or sizing kind fails
// to compile.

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

/**
 * Whether a step of Today's stored plan is already done in Groww. A plan keeps its actions for
 * the month, so a done step no longer asks anything of him.
 */
function stepDone(action: PickAction): boolean {
  return action.step?.groww_done === true
}

/** What Today, acting on Fund picks, says of a stock, for Trend 20 Today to set beside its own word. */
export function todaySays(action: PickAction | null): string {
  if (action === null) return 'Today names no action for it.'
  if (stepDone(action))
    return `Today’s ${ACTION_TAG[action.action].toLowerCase()} is done in Groww, ${holdsNow(action) ? 'so it holds it now' : 'and you hold none now'}.`
  switch (action.action) {
    case 'sell':
      return 'Today says sell all of it: the fund list no longer names it.'
    case 'trim':
      return 'Today says trim it: you hold more than its share of the fund list.'
    case 'buy':
      switch (action.sizing.kind) {
        case 'shares':
          return 'Today says buy it: it is on the fund list.'
        case 'below_one_share':
          return 'Today cannot buy it: one share costs more than its share of your money.'
        case 'no_price':
          return 'Today names it on the fund list, but has no price to size a buy from yet.'
        case 'no_budget':
          return 'Today names it on the fund list, but has no share count for it yet.'
      }
    case 'add':
      return 'Today says add to it: you hold less than its share of the fund list.'
    case 'hold':
      return 'Today says hold it.'
    case 'keep':
      return 'Today keeps it as it is: it ranks just outside the fund list.'
  }
}

/**
 * Which way Today, acting on Fund picks, moves a stock now: `sells` all of it, `trims` some of
 * it, and `none` when it names no action it can take.
 */
export type TodayStance = 'buys' | 'sells' | 'trims' | 'holds' | 'none'

export function todayStance(action: PickAction | null): TodayStance {
  if (action === null) return 'none'
  if (stepDone(action)) return holdsNow(action) ? 'holds' : 'none'
  switch (action.action) {
    case 'buy':
      // Today buys only what it can size: a buy with no share count asks nothing yet.
      switch (action.sizing.kind) {
        case 'shares':
          return 'buys'
        case 'below_one_share':
        case 'no_price':
        case 'no_budget':
          return 'none'
      }
    case 'add':
      return 'buys'
    case 'sell':
      return 'sells'
    case 'trim':
      return 'trims'
    case 'hold':
    case 'keep':
      return 'holds'
  }
}

/** Whether Today, acting on Fund picks, counts the stock as on its fund list. */
export function onFundList(action: ActionKind | null): boolean {
  switch (action) {
    case 'buy':
    case 'add':
    case 'hold':
    case 'trim':
      return true
    case 'sell':
    case 'keep':
    case null:
      return false
  }
}

/**
 * Whether he holds the stock as Today last saw it: Groww's count since a stored plan was built
 * when there is one, else whether the action is about shares he holds.
 */
export function holdsNow(action: PickAction): boolean {
  const synced = action.step?.groww_quantity
  if (synced != null) return new Big(synced).gt(0)
  switch (action.action) {
    case 'buy':
      return false
    case 'add':
    case 'trim':
    case 'hold':
    case 'keep':
    case 'sell':
      return true
  }
}

/** One step of the plan as the Overview lists it: `Sell all 10 shares`, `Buy 3 more shares`, `Sell the 4 shares left`. */
export function nextStepLine(action: ActionKind, shares: string | null, partDone: boolean): string {
  if (shares === null) return ACTION_TAG[action]
  const sale = action === 'sell' || action === 'trim'
  if (partDone) return `${sale ? 'Sell' : 'Buy'} the ${formatShares(shares)} left`
  switch (action) {
    case 'sell':
      return `Sell all ${formatShares(shares)}`
    case 'add':
      return `Buy ${moreShares(shares)}`
    case 'trim':
      return `Sell ${formatShares(shares)}`
    default:
      return `Buy ${formatShares(shares)}`
  }
}

/** The two steps of a plan, in the order he does them. Hold and keep go in "Nothing to do". */
export const STEPS = [
  {
    id: 'sales',
    kinds: ['sell', 'trim'],
    title: 'Sell and trim',
    lead: 'Do these first to free cash.',
  },
  {
    id: 'purchases',
    kinds: ['buy', 'add'],
    title: 'Buy and add',
    lead: 'Buy once the sale money shows in Groww. It can take until the next trading day. Check Available to invest in Groww first.',
  },
] as const satisfies readonly { id: string; kinds: readonly ActionKind[]; title: string; lead: string }[]

export type StepKind = (typeof STEPS)[number]['kinds'][number]
export type QuietAction = ActionOf<Exclude<ActionKind, StepKind>>

export function isQuiet(action: PickAction): action is QuietAction {
  return action.action === 'hold' || action.action === 'keep'
}

/** 1st, 2nd, 3rd, 4th, 11th, 12th, 13th, 21st, 112th. */
export function ordinal(n: number): string {
  const tens = n % 100
  if (tens >= 11 && tens <= 13) return `${n}th`
  switch (n % 10) {
    case 1:
      return `${n}st`
    case 2:
      return `${n}nd`
    case 3:
      return `${n}rd`
    default:
      return `${n}th`
  }
}

/** How many stocks the list holds. The API gives one action for every pick, and only picks buy, add, trim or hold. */
export function listSize(counts: PicksCounts): number {
  return counts.buy + counts.add + counts.trim + counts.hold
}

/** The size of a step: what to do, and roughly what it is worth. */
export interface SizeLine {
  lead: string
  note: string
}

export function sizeLine(action: PickAction, portfolio: PicksPortfolio): SizeLine {
  const progress = stepProgress(action)
  if (progress !== null) return progress
  switch (action.action) {
    case 'buy':
      return buySize(action.sizing, portfolio)
    case 'add':
      return { lead: `Buy ${moreShares(action.shares)}`, note: `about ${formatAboutInr(action.amount)}` }
    case 'trim':
      return { lead: `Sell ${formatShares(action.shares)}`, note: `about ${formatAboutInr(action.amount)}` }
    case 'sell':
      return { lead: `Sell all ${formatShares(action.shares)}`, note: heldValue(action.held.value) }
    case 'hold':
    case 'keep':
      return { lead: `You hold ${formatShares(action.held.quantity)}`, note: heldValue(action.held.value) }
  }
}

function buySize(sizing: Sizing, portfolio: PicksPortfolio): SizeLine {
  switch (sizing.kind) {
    case 'shares':
      return { lead: `Buy ${formatShares(sizing.shares)}`, note: `about ${formatAboutInr(sizing.amount)}` }
    case 'below_one_share':
      return { lead: 'Cannot buy', note: 'One share costs more than this stock’s share of your money.' }
    case 'no_price':
      return { lead: 'No share count', note: 'No price is on file yet.' }
    case 'no_budget':
      return {
        lead: 'No share count',
        note: portfolio.holdings_as_of === null ? 'Groww holdings are not synced yet.' : 'None of your holdings has a price yet.',
      }
  }
}

function moreShares(count: number | string): string {
  const shares = new Big(count)
  return `${formatQuantity(shares.toFixed())} more ${shares.eq(1) ? 'share' : 'shares'}`
}

/** A step he ticked or that Groww shows done. */
export function isDone(step: PickStep | null): boolean {
  return step !== null && (step.placed_at !== null || step.groww_done)
}

/** What the plan said to do, in lower case after "The plan was to". Null for a stock with nothing to place. */
function planWas(action: PickAction): string | null {
  switch (action.action) {
    case 'sell':
      return `sell all ${formatShares(action.shares)}`
    case 'trim':
      return `sell ${formatShares(action.shares)}`
    case 'add':
      return `buy ${moreShares(action.shares)}`
    case 'buy':
      return action.sizing.kind === 'shares' ? `buy ${formatShares(action.sizing.shares)}` : null
    case 'hold':
    case 'keep':
      return null
  }
}

/**
 * A step already done leads with that, one with a split or bonus since its price leads with the
 * warning, and one Groww shows part done leads with what is left, so the row never asks for
 * shares he has already traded or counts sized before the share count changed. Null for a step
 * not yet started.
 */
export function stepProgress(action: PickAction): SizeLine | null {
  const step = action.step
  const was = planWas(action)
  if (step === null || was === null) return null
  if (isDone(step)) return { lead: 'Done', note: `The plan was to ${was}.` }
  if (step.split_since !== null) {
    return {
      lead: `A split or bonus on ${formatIstDate(step.split_since)} changed the share count. Check this step before you place it.`,
      note: `The plan said to ${was}, counted before the change.`,
    }
  }
  if (action.action === 'sell' && step.shares_left === null && step.groww_quantity !== null && !new Big(step.groww_quantity).eq(action.shares)) {
    const counted = formatQuantity(new Big(action.shares).toFixed())
    const worth = action.held.value === null ? '' : ` About ${formatAboutInr(action.held.value)} for the ${counted} the plan counted.`
    return { lead: 'Sell all your shares', note: `Groww shows ${formatQuantity(new Big(step.groww_quantity).toFixed())}, and the plan counted ${counted}.${worth}` }
  }
  if (step.groww_differs && step.shares_left === null && step.groww_quantity !== null && action.action !== 'sell') {
    const counted = action.action === 'buy' ? '0' : action.held.quantity
    return {
      lead: `Check this step. Groww shows ${formatShares(step.groww_quantity)}, and the plan counted ${formatQuantity(new Big(counted).toFixed())}.`,
      note: `The plan said to ${was}.`,
    }
  }
  if (step.shares_left === null || step.groww_quantity === null || step.expected_quantity === null) return null
  const sale = action.action === 'sell' || action.action === 'trim'
  return sale
    ? {
        lead: `${moreShares(step.shares_left)} to sell`,
        note: `Groww shows ${formatShares(step.groww_quantity)}. The plan aims for ${formatShares(step.expected_quantity)}.`,
      }
    : {
        lead: `${moreShares(step.shares_left)} to buy`,
        note: `Groww shows ${formatQuantity(new Big(step.groww_quantity).toFixed())} of the ${formatShares(step.expected_quantity)} the plan aims for.`,
      }
}

function heldValue(value: string | null): string {
  return value === null ? 'no price on file yet' : `about ${formatAboutInr(value)}`
}

/** The step in words, at the plan's price when there is a plan, else at the last close. */
export function stepSentence(action: PickAction): string {
  const progress = stepProgress(action)
  if (progress !== null) return `${progress.lead.endsWith('.') ? progress.lead : `${progress.lead}.`} ${progress.note}`
  const each = action.step?.plan_price ?? action.price?.close ?? null
  const at = each === null ? 'at the market.' : `at the market, about ${formatRupees(each)} each.`
  switch (action.action) {
    case 'sell':
      return `Sell all ${formatShares(action.shares)} ${at}`
    case 'trim':
      return `Sell ${formatShares(action.shares)} ${at}`
    case 'add':
      return `Buy ${moreShares(action.shares)} ${at}`
    case 'buy':
      return buyStep(action.sizing, at)
    case 'hold':
    case 'keep':
      return 'Nothing to do with this stock in this plan.'
  }
}

function buyStep(sizing: Sizing, at: string): string {
  switch (sizing.kind) {
    case 'shares':
      return `Buy ${formatShares(sizing.shares)} ${at}`
    case 'below_one_share':
      return 'Nothing to buy. One share costs more than this stock’s share of your money.'
    case 'no_price':
    case 'no_budget':
      return 'No share count yet, so there is nothing to buy for now.'
  }
}

/** `The plan priced it at ₹140, the close on 24 Nov 2026.` Null with no plan price. */
export function planPriceLine(step: PickStep | null): string | null {
  if (step?.plan_price == null) return null
  const day = step.plan_price_day === null ? '' : `, the close on ${formatIstDate(step.plan_price_day)}`
  return `The plan priced it at ${formatRupees(step.plan_price)}${day}.`
}

/** `₹152 at the last close, 8.6% above the plan's price.` Null when the close has not moved off it. */
export function driftLine(action: PickAction): string | null {
  const drift = action.step?.drift_pct
  if (drift == null || action.price === null) return null
  const moved = new Big(drift).round(1, Big.roundHalfUp)
  if (moved.eq(0)) return null
  const way = moved.gt(0) ? 'above' : 'below'
  return `${formatRupees(action.price.close)} at the last close, ${formatShare(moved.abs().toFixed(1))} ${way} the plan’s price.`
}

const STALE_AFTER_DAYS = 3

function daysOld(asOf: string, day: string): number {
  return (Date.parse(istDateOf(asOf)) - Date.parse(day)) / 86_400_000
}

/** A warning when Groww's holdings are days old, so the share counts may be too. */
export function staleHoldingsNote(asOf: string, holdingsAsOf: string | null): string | null {
  if (holdingsAsOf === null) return null
  return daysOld(asOf, holdingsAsOf) > STALE_AFTER_DAYS
    ? `Groww last confirmed your holdings on ${formatIstDate(holdingsAsOf)}. The share counts below may be out of date.`
    : null
}

/** With a plan, the plan's counts stay as built, and only what Groww shows of each step can be old. */
export function stalePlanNote(asOf: string, syncedAt: string | null): string | null {
  if (syncedAt === null) return null
  const synced = istDateOf(syncedAt)
  return daysOld(asOf, synced) > STALE_AFTER_DAYS
    ? `Groww last synced on ${formatIstDate(synced)}. What it shows of each step may be out of date.`
    : null
}

function joined(standing: Standing, month: PicksMonth, size: number): boolean {
  return month.previous_month !== null && (standing.previous_rank === null || standing.previous_rank > size)
}

// A stored plan states his holding as it was when the plan was built, so it stays true after he trades.
const HELD_NONE = 'You held none when the plan was built.'

/**
 * What a target or a held pick's share is a part of. With cash he stated, the plan spreads his
 * stocks and that money together.
 */
function ofMoney(withCash: boolean): string {
  return withCash ? 'of your stocks and Groww money' : 'of your stock money'
}

/** The plan counts money he stated was waiting in Groww, so shares are of his stocks and that money. */
export function countsCash(plan: PicksPlan | null): boolean {
  return plan !== null && plan.cash_stated && new Big(plan.cash).gt(0)
}

/** The one-line reason on a row, in plain words. `withCash` is a plan that counts Groww money. */
export function rowReason(action: PickAction, month: PicksMonth, size: number, withCash = false): string {
  const now = formatMonthName(month.month, { year: false })
  const planned = action.step !== null
  const none = planned ? HELD_NONE : 'You hold none.'
  switch (action.action) {
    case 'buy':
      return joined(action.standing, month, size)
        ? `It joined the fund list in ${now}, as the ${ordinal(action.standing.rank)} most held stock. ${none}`
        : `It is the ${ordinal(action.standing.rank)} most held stock on the fund list. ${none}`
    case 'add':
      return planned
        ? `It is the ${ordinal(action.standing.rank)} most held stock, and you held less than its target share when the plan was built.`
        : `It is the ${ordinal(action.standing.rank)} most held stock, and you hold less than its target share.`
    case 'trim':
      return planned
        ? `It is the ${ordinal(action.standing.rank)} most held stock, but it took more ${ofMoney(withCash)} than its target share when the plan was built.`
        : `It is the ${ordinal(action.standing.rank)} most held stock, but it takes more of your stock money than its target share.`
    case 'sell':
      return action.standing === null
        ? 'No scheme we read holds it now.'
        : `It is now the ${ordinal(action.standing.rank)} most held stock. A stock is kept down to the ${ordinal(action.exit_rank)}.`
    case 'hold':
      return HOLD_NOTE[action.why]
    case 'keep':
      return quietNote(action)
  }
}

/** The Why list in the dialog, one plain sentence each, built from the stored facts. `withCash` is a plan that counts Groww money. */
export function whyLines(action: PickAction, month: PicksMonth, size: number, withCash = false): string[] {
  const lines: string[] = []
  const planned = action.step !== null
  const of = ofMoney(withCash)
  if (action.standing !== null) lines.push(...standingLines(action, action.standing, month, size))
  switch (action.action) {
    case 'buy':
      lines.push(`${target(action, of)} ${planned ? HELD_NONE : 'You hold none.'}`)
      break
    case 'add':
    case 'trim':
      lines.push(`${target(action, of)} ${heldShare(action.current_weight_pct, planned, of)}`)
      break
    case 'hold':
      lines.push(holdReason(action, planned, of))
      break
    case 'keep':
      lines.push(
        `It is the ${ordinal(action.standing.rank)} most held stock. Stocks from the ${ordinal(size + 1)} to the ${ordinal(action.exit_rank)} are kept, but not added to.`,
      )
      break
    case 'sell':
      lines.push(
        action.standing === null
          ? `No scheme we read holds it. None of the ${month.schemes_read} schemes read for ${formatMonthName(month.month)} has it.`
          : `It is the ${ordinal(action.standing.rank)} most held stock. A stock is kept down to the ${ordinal(action.exit_rank)}.`,
      )
      // A sale's share is of his priced stocks alone, kept ones included, whatever the plan's cash.
      if (action.current_weight_pct !== null) lines.push(`Its target is 0%. ${heldShare(action.current_weight_pct, planned, 'of your stocks')}`)
      break
  }
  if (action.industry !== null) lines.push(`The fund files list it under ${action.industry}.`)
  return lines
}

function standingLines(action: PickAction, standing: Standing, month: PicksMonth, size: number): string[] {
  const now = formatMonthName(month.month, { year: false })
  const before = month.previous_month === null ? null : formatMonthName(month.previous_month, { year: false })
  const lines: string[] = []
  if (before !== null) {
    const was = standing.previous_rank
    const moved =
      was === null
        ? `No scheme we read held it in ${before}. It is the ${ordinal(standing.rank)} most held in ${now}.`
        : was === standing.rank
          ? `${ordinal(standing.rank)} most held in both ${before} and ${now}.`
          : `${ordinal(was)} most held in ${before}, ${ordinal(standing.rank)} in ${now}.`
    const onList = standing.rank <= size
    const wasOnList = was !== null && was <= size
    if (onList && !wasOnList && action.action !== 'keep') lines.push(`It joined the fund list in ${now}. ${moved}`)
    else if (!onList && wasOnList) lines.push(`It left the fund list in ${now}. ${moved}`)
    else lines.push(moved)
  }
  lines.push(`${standing.schemes} of the ${month.schemes_read} schemes read ${standing.schemes === 1 ? 'holds' : 'hold'} it.`)
  if (before !== null) {
    const bought = standing.added + standing.increased
    const sold = standing.reduced + standing.removed
    lines.push(`${bought} ${bought === 1 ? 'scheme' : 'schemes'} bought more in ${now} and ${sold} sold some.`)
  }
  return lines
}

function target(action: ActionOf<'buy' | 'add' | 'trim'>, of: string): string {
  const share = formatShare(action.target_weight_pct)
  // Rounding alone moves a target by 0.01, so only a real gap means the cap held it down.
  return new Big(action.uncapped_weight_pct).minus(action.target_weight_pct).gt('0.02')
    ? `Its target is ${share} ${of}, the most any one stock gets.`
    : `Its target is ${share} ${of}.`
}

function heldShare(share: string, planned: boolean, of: string): string {
  return planned ? `You held ${formatShare(share)} ${of} when the plan was built.` : `You hold ${formatShare(share)}.`
}

function holdReason(action: ActionOf<'hold'>, planned: boolean, of: string): string {
  const goal = formatShare(action.target_weight_pct)
  const held = planned ? `You held ${formatShare(action.current_weight_pct)} when the plan was built` : `You hold ${formatShare(action.current_weight_pct)}`
  switch (action.why) {
    case 'within_band':
      return `Its target is ${goal} ${of}. ${held}, close enough to leave as it is.`
    case 'under_one_share':
      return `Its target is ${goal} ${of}. ${held}, and the gap is smaller than one share.`
    case 'no_price':
      return `Its target is ${goal} ${of}. With no price on file, what you hold cannot be compared with it yet.`
  }
}

const HOLD_NOTE: Record<ActionOf<'hold'>['why'], string> = {
  within_band: 'Close to its target share.',
  under_one_share: 'Off its target by less than one share.',
  no_price: 'No price on file yet.',
}

/** The short note beside a stock in the "Nothing to do" list. */
export function quietNote(action: QuietAction): string {
  switch (action.action) {
    case 'hold':
      return HOLD_NOTE[action.why]
    case 'keep':
      return `Kept as the ${ordinal(action.standing.rank)} most held. It is sold if it falls below the ${ordinal(action.exit_rank)}.`
  }
}

/** The heading over the share bar in the dialog. A sale's share is of his stocks alone. */
export function shareBarTitle(action: PickAction, withCash: boolean): string {
  const of = action.action === 'sell' ? 'of your stocks' : ofMoney(withCash)
  return action.step !== null ? `Your share ${of} when the plan was built` : `Your share ${of}`
}

/** The bar in the dialog: his share of his stock money against the target. Null for a keep, which has no target. */
export function shareBar(action: PickAction): { held: string; target: string } | null {
  switch (action.action) {
    case 'buy':
      return { held: '0', target: action.target_weight_pct }
    case 'add':
    case 'trim':
      return { held: action.current_weight_pct, target: action.target_weight_pct }
    case 'hold':
      return action.current_weight_pct === null ? null : { held: action.current_weight_pct, target: action.target_weight_pct }
    case 'sell':
      return action.current_weight_pct === null ? null : { held: action.current_weight_pct, target: '0' }
    case 'keep':
      return null
  }
}

const MARKET_MOVES = 'The market price may change before you place it in Groww.'

/** The line under the price grid, saying what the prices are for. */
export function pricesNote(action: PickAction, month: PicksMonth): string {
  const name = formatMonthName(month.month, { year: false })
  switch (action.action) {
    case 'buy':
    case 'add':
      return action.price?.month_high == null
        ? MARKET_MOVES
        : `The ${name} low and high are where it traded while the funds bought it, shown for context and not as a limit. ${MARKET_MOVES}`
    case 'sell':
    case 'trim':
      return MARKET_MOVES
    case 'hold':
    case 'keep':
      return 'Nothing to place for this stock this month.'
  }
}

/** `If you skip this step, you keep your 500 shares.` Null for a stock with nothing to do, and for a done step. */
export function skipSentence(action: PickAction): string | null {
  const step = action.step
  if (isDone(step) || step?.split_since != null) return null
  if (step !== null && step.can_tick && (step.shares_left !== null || step.groww_differs) && step.groww_quantity !== null) {
    return `If you stop here, you keep ${formatShares(step.groww_quantity)}.`
  }
  switch (action.action) {
    case 'sell':
    case 'trim':
      return `If you skip this step, you keep your ${formatShares(action.held.quantity)}.`
    case 'add':
      return `If you skip this step, you keep your ${formatShares(action.held.quantity)} and add none.`
    case 'buy':
      return action.sizing.kind === 'shares' ? 'If you skip this step, you do not buy it.' : null
    case 'hold':
    case 'keep':
      return null
  }
}

const STAGE: Record<SectorStage, string> = {
  not_started: 'is not beating the Nifty 500',
  starting: 'trails the Nifty 500 but is catching up',
  just_started: 'started beating the Nifty 500 within the last 8 weeks',
  underway: 'has been beating the Nifty 500 for more than 8 weeks',
  fading: 'is ahead of the Nifty 500, but its lead is shrinking',
}

/** One plain sentence on the stock's sector trend. */
export function sectorSentence(sector: PickSector): string {
  return `${sector.name} ${sector.stage === null ? 'has no trend reading yet' : STAGE[sector.stage]}.`
}

/**
 * What the sells and trims free against what the buys and adds cost, for a preview with no
 * plan. Null when there is nothing sized to place.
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

function newest(days: readonly string[]): string {
  return days.reduce((latest, day) => (day > latest ? day : latest))
}

/**
 * `Prices are closing prices from 20 Nov 2026.`, from the newest close behind any action. With a
 * plan, the plan's rupees are at its own closes, so the line names the day of those. Null with no price.
 */
export function pricesLine(actions: readonly PickAction[], planned: boolean): string | null {
  if (planned) {
    const days = actions.flatMap((action) => (action.step?.plan_price_day == null ? [] : [action.step.plan_price_day]))
    if (days.length === 0) return null
    return new Set(days).size === 1
      ? `The plan’s prices are closing prices from ${formatIstDate(newest(days))}.`
      : `The plan’s prices are the latest closes on file when it was built, up to ${formatIstDate(newest(days))}.`
  }
  const days = actions.flatMap((action) => (action.price === null ? [] : [action.price.close_date]))
  return days.length === 0 ? null : `Prices are closing prices from ${formatIstDate(newest(days))}.`
}

/** `October 2026 list from 472 of 480 fund schemes.` */
export function coverageLine(month: PicksMonth): string {
  return `${formatMonthName(month.month)} list from ${month.schemes_read} of ${month.schemes_expected} fund schemes.`
}

/** The "Since you started" card. */
export function trackingSentence(startedOn: string | null): string {
  return startedOn === null
    ? 'Tracking begins with your first plan.'
    : `Tracking began on ${formatIstDate(startedOn)}. Once 30 days have passed, this card compares your Groww stocks with the Nifty 50.`
}

function counted(count: number, one: string, many: string): string {
  return count === 0 ? `no ${many}` : `${count} ${count === 1 ? one : many}`
}

/** The "How close you are" card, under the match figure. `withCash` is a plan that counts Groww money. */
export function matchSentence(pct: string | null, actions: readonly PickAction[], planned: boolean, synced: boolean, withCash = false): string {
  if (!synced) return 'Your Groww holdings have to sync first. Then this card shows how close you are to the fund list.'
  if (pct === null) return 'A stock you hold has no price on file yet, so how close you are cannot be worked out.'
  let sales = 0
  let purchases = 0
  for (const action of actions) {
    switch (action.action) {
      case 'sell':
      case 'trim':
        sales += 1
        break
      case 'add':
        purchases += 1
        break
      case 'buy':
        if (action.sizing.kind === 'shares') purchases += 1
        break
      case 'hold':
      case 'keep':
        break
    }
  }
  const calls = `${counted(sales, 'sale', 'sales')} and ${counted(purchases, 'purchase', 'purchases')}`
  return `${ofMoney(withCash)} is already where the fund list puts it. ${planned ? `This plan calls for ${calls}.` : `Following the list today would take ${calls}.`}`
}

export const KEPT_OUTSIDE = 'Stocks you keep just outside the list are left out of this figure.'

/** `Plan from the October 2026 fund list`, or a preview's title when there is no plan yet. */
export function planTitle(month: string, planned: boolean): string {
  return `${planned ? 'Plan' : 'Preview'} from the ${formatMonthName(month)} fund list`
}

/** `Fund holdings as of 31 Oct 2026, 25 days old`: a fund month's holdings are as of its last day. */
export function holdingsAgeLine(month: string, asOf: string): string {
  const [year, number] = month.split('-').map(Number)
  const end = new Date(Date.UTC(year ?? 0, number ?? 0, 0)).toISOString().slice(0, 10)
  const days = Math.round((Date.parse(istDateOf(asOf)) - Date.parse(end)) / 86_400_000)
  return `Fund holdings as of ${formatIstDate(end)}, ${days} ${days === 1 ? 'day' : 'days'} old`
}

export function nextListLine(plan: PicksPlan): string {
  return `This plan stands until the next list, due about ${formatIstDate(plan.next_list_due)}`
}

export function growwSyncedLine(syncedAt: string | null): string {
  return syncedAt === null ? 'Groww has not synced yet' : `Groww synced ${formatIstDate(syncedAt)}`
}

export function progressLine(plan: PicksPlan): string {
  return `${plan.steps_done} of ${plan.steps_total} ${plan.steps_total === 1 ? 'step' : 'steps'} done`
}

/** The banners over a plan that the list or the rule changed under. */
export function planChangedNotes(plan: PicksPlan, month: PicksMonth): string[] {
  const notes: string[] = []
  if (plan.list_changed_on !== null) {
    notes.push(
      `The ${formatMonthName(month.month)} fund list was corrected on ${formatIstDate(plan.list_changed_on)}, after this plan was built. The plan keeps its steps and your ticks.`,
    )
  }
  if (plan.rule_changed) notes.push('The rule that turns the list into steps changed after this plan was built. The plan keeps its steps and your ticks.')
  return notes
}

export const PREVIEW_NOTE = 'This is a preview, not a plan, so it has no ticks. Its numbers move with each price and each Groww sync.'

/** `A`, `A and B`, `A, B and C`. */
export function namesList(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

const DO_NOT_ACT = 'Do not act on the share counts below until this clears.'

const WAITING: Record<PlanWaiting, (names: readonly string[]) => string> = {
  no_groww_sync: () => 'A plan is made once your Groww holdings have synced.',
  stale_groww_sync: () => 'A plan is made once Groww syncs again. Its last sync is older than the last trading day.',
  incomplete_groww_sync: () => `Groww holds a stock the app does not know yet, so no plan is built. See Settings, System. ${DO_NOT_ACT}`,
  missing_close: () => 'A plan is made once every stock here has a closing price on file.',
  split_pending: (names) =>
    `A split or bonus is being applied to ${names.length === 0 ? 'a stock here' : namesList(names)}, so the plan waits until the prices and Groww’s share count both show it. ${DO_NOT_ACT}`,
  no_stock_money: () => 'A plan is made once your Groww holdings have stock money to split.',
  not_built: () => 'Everything a plan needs is in place. It is made within the next few minutes.',
}

/** Why there is no plan yet. `names` are the stocks a split wait is about. */
export function waitingNote(waiting: PlanWaiting | null, names: readonly string[] = []): string | null {
  return waiting === null ? null : WAITING[waiting](names)
}

/** `Built with ₹54,000 of money in Groww`, for a plan he rebuilt with the cash he stated. Null for a plan the job built. */
export function builtWithLine(plan: PicksPlan): string | null {
  if (!plan.cash_stated) return null
  return new Big(plan.cash).gt(0) ? `Built with ${formatRupees(plan.cash)} of money in Groww` : 'Built with no money in Groww'
}

export const STOCKS_ONLY_NOTE = 'This plan counts your stocks only. If money is waiting in Groww, enter it and rebuild, so the buys count it.'

/** The warning on a plan sized across a split or bonus recorded only after it was built. Null with none. */
export function lateSplitNote(plan: PicksPlan): string | null {
  if (plan.late_split.length === 0) return null
  const names = namesList(plan.late_split)
  return `A split or bonus on ${names} was recorded after this plan was built. The plan is wrong for ${names} and its other amounts may be off. Rebuild it before you place any step.`
}

export const REBUILD_BUTTON = 'Rebuild this plan'
export const BUILD_BUTTON = 'Build a plan with your Groww cash'
export const CASH_LABEL = 'Money waiting in Groww'
export const CASH_HINT = 'Copy the Available to invest figure from Groww now. Enter 0 if none of it is for stocks.'
export const USE_AMOUNT_BUTTON = 'Yes, use this amount'
export const CHANGE_AMOUNT_BUTTON = 'Change the amount'

export function sendRebuildButton(planned: boolean): string {
  return planned ? 'Rebuild the plan' : 'Build the plan'
}

export const EARLIER_SALES_REBUILD = 'Tax on sales you already made is not in the new plan’s figure. Upload those trades on Portfolio, Holdings.'

/** What the dialog says of the shares it will build from, as of Groww's latest sync time. */
export function growwSharesLine(syncedAt: string | null): string {
  return syncedAt === null
    ? 'Groww has not synced your shares yet.'
    : `Groww’s shares here are from ${formatAsOf(syncedAt)}. If you bought or sold since then, wait for the next sync, or the app counts that money twice.`
}

export function rebuildLine(planned: boolean): string {
  return planned ? 'The app works the plan out again from those shares and this money. Your ticks start again.' : 'The app works the plan out from those shares and this money.'
}

const CASH_NEEDED = 'Enter the money waiting in Groww. Enter 0 if none of it is for stocks.'
const CASH_SHAPE = 'Use digits, commas and one decimal point with at most two places, such as 54,000.'
export const CASH_REFUSED = `The app could not take this amount. ${CASH_SHAPE}`

// The rupees before the decimal point: plain digits, Indian grouping (54,000 or 5,40,000), or
// groups of three (540,000). A comma anywhere else could hide a slip that changes the amount.
const WHOLE_RUPEES = [/^[0-9]+$/, /^[0-9]{1,2}(,[0-9]{2})*,[0-9]{3}$/, /^[0-9]{1,3}(,[0-9]{3})+$/]

/**
 * The amount he typed, as the decimal string the api takes, or what is wrong with it. Commas are
 * dropped, and the text never becomes a JS number.
 */
export function readCash(text: string): { cash: string } | { problem: string } {
  const typed = text.trim()
  if (typed === '') return { problem: CASH_NEEDED }
  const parts = /^([0-9,]+)(?:\.([0-9]{1,2}))?$/.exec(typed)
  const whole = parts?.[1]
  if (whole === undefined || !WHOLE_RUPEES.some((shape) => shape.test(whole))) return { problem: CASH_SHAPE }
  const places = parts?.[2]
  const digits = whole.replaceAll(',', '').replace(/^0+(?=[0-9])/, '')
  if (digits.length > 12) return { problem: 'That is more than the app can hold. Check the amount.' }
  return { cash: places === undefined ? digits : `${digits}.${places}` }
}

/** The second confirm, when the amount is more than his stocks are worth. Null when it is not, or when he holds no stocks. */
export function extraZeroCheck(cash: string, stockValue: string): string | null {
  if (new Big(stockValue).eq(0) || !new Big(cash).gt(stockValue)) return null
  const amount = cash.includes('.') ? formatInr(cash) : formatRupees(cash)
  return `${amount} is more than your stocks are worth (about ${formatAboutInr(stockValue)}). Check for an extra zero.`
}

export const PLAN_CHANGED_NOTE = 'The plan changed since this page loaded. The page now shows the current plan. Close this and open it again to rebuild it.'
export const PLAN_CHANGED_WHILE_OPEN = 'The plan changed while this was open, so nothing was sent. Close this and open it again to rebuild the plan now shown.'
export const TICK_SAVING = 'A tick is being saved. You can rebuild once it is.'

/** Why a rebuild built nothing, in plain words. */
export function rebuildRefusedNote(refusal: PlanRebuildRefused): string {
  switch (refusal.reason) {
    case 'tick_after_sync': {
      const name = refusal.name ?? 'a step'
      return `You ticked ${name} on ${formatIstDateTime(refusal.placed_at)}. Groww’s shares are from ${formatIstDateTime(refusal.synced_at)}. Rebuild after Groww’s next sync.`
    }
    case 'plan_changed':
      return PLAN_CHANGED_NOTE
    case 'no_fund_list':
      return 'No fund list is loaded yet, so there is nothing to build a plan from.'
    default:
      return WAITING[refusal.reason](refusal.waiting_for)
  }
}

/** The rows of the cost card, at the plan's prices, and the money he stated was in Groww. */
export function costLines(plan: PicksPlan): { label: string; value: string }[] {
  return [
    { label: 'Sales', value: `about ${formatRupees(plan.sales)}` },
    { label: 'Charges on the sales', value: `about ${formatRupees(plan.sale_charges)}` },
    { label: 'Buys', value: `about ${formatRupees(plan.buys)}` },
    { label: 'Charges on the buys', value: `about ${formatRupees(plan.buy_charges)}` },
    ...(plan.cash_stated ? [{ label: 'Money already in Groww', value: formatRupees(plan.cash) }] : []),
  ]
}

/**
 * Why money the plan counted can be left over, or why a top-up is needed though he stated cash.
 * The top-up sentence is given only when the charges alone cover the top-up, since that is all it
 * explains. Null otherwise.
 */
export function cashNote(plan: PicksPlan): string | null {
  if (!countsCash(plan)) return null
  const needed = new Big(plan.cash_needed)
  if (needed.eq(0)) return null
  if (needed.lt(0)) return 'Money can stay unspent when your stocks are already within 1 point of their targets.'
  return needed.lte(new Big(plan.sale_charges).plus(plan.buy_charges)) ? 'Charges come on top of the buys, so a small top-up can be needed.' : null
}

export const EARLIER_SALES_TAX = 'Tax on sales you made under the earlier plan is not in this figure unless you uploaded those trades.'

/** `New money needed in Groww` or `Left over in Groww`, and how much. */
export function cashLine(plan: PicksPlan): { label: string; value: string } {
  const needed = new Big(plan.cash_needed)
  return {
    label: needed.gt(0) ? 'New money needed in Groww' : 'Left over in Groww',
    value: `about ${formatRupees(needed.abs().toFixed(4))}`,
  }
}

const UPLOAD_TRADES = 'Upload your trades on Portfolio, Holdings to work it out there.'

/** What would give the left-out sales an estimate: uploading trades, or each lot's own reason. */
function remedies(saleActions: readonly PickAction[]): string[] {
  const refused = saleActions.flatMap((action) => (action.step?.tax_refused_kind == null ? [] : [{ name: action.name, step: action.step }]))
  const lots = refused.flatMap(({ name, step }) => (step.tax_refused_kind === 'lot' && step.tax_refused !== null ? [`${name}: ${step.tax_refused}`] : []))
  return [...(refused.some(({ step }) => step.tax_refused_kind === 'trades') ? [UPLOAD_TRADES] : []), ...lots]
}

function sales(count: number): string {
  return `${count} ${count === 1 ? 'sale' : 'sales'}`
}

/**
 * The tax lines under the cost card, apart from the cash: the tax is a bill he pays later. A
 * sale with no estimate may be a loss that lowers the bill, so a figure that leaves sales out
 * covers only the rest and says how many it leaves out.
 */
export function taxLines(plan: PicksPlan, saleActions: readonly PickAction[]): string[] {
  const saleCount = saleActions.length
  if (saleCount === 0) return ['This plan sells nothing, so it adds no tax.']
  const missing = plan.tax_unestimated
  if (plan.tax === null) {
    if (missing >= saleCount) return ['Tax not estimated.', ...(plan.tax_refused === null ? [] : [plan.tax_refused]), ...remedies(saleActions)]
    return [plan.tax_refused === null ? 'Tax not estimated.' : `Tax not estimated. ${plan.tax_refused}`, ...remedies(saleActions)]
  }
  const tax = new Big(plan.tax)
  const about = formatRupees(tax.abs().toFixed(4))
  const counted = saleCount - missing
  const lowers = tax.lt(0)
  const lead =
    missing === 0
      ? lowers
        ? `These sales lower your tax for the year by about ${about}.`
        : `Set aside for tax: about ${about}.`
      : lowers
        ? `The ${counted === 1 ? 'sale that could be estimated lowers' : `${counted} sales that could be estimated lower`} your tax for the year by about ${about}.`
        : `Tax on the ${counted === 1 ? 'sale' : `${counted} sales`} that could be estimated: about ${about}.`
  const left = missing === 0 ? [] : [`${sales(missing)} ${missing === 1 ? 'is' : 'are'} not in this figure.`, ...remedies(saleActions)]
  const lines = [lead, ...left, 'Groww pays you the full sale money. The tax is yours to pay later.']
  if (plan.exemption_used !== null && new Big(plan.exemption_used).gt(0)) {
    const used = formatRupees(plan.exemption_used)
    lines.push(
      missing === 0
        ? `It uses ${used} of your ₹1.25 lakh yearly long-term exemption.`
        : `The sales that could be estimated use ${used} of your ₹1.25 lakh yearly long-term exemption.`,
    )
  }
  return lines
}

export function tradesThroughLine(plan: PicksPlan): string {
  return plan.trades_through === null ? 'No trades were uploaded when this plan was built.' : `Based on trades uploaded up to ${formatIstDate(plan.trades_through)}.`
}

export const NO_PLAN_MONEY = 'Charges, gains and tax are worked out once a plan is made.'

export const CHARGES_NOTE = 'Charges are estimates. Check them against a Groww contract note.'

/** A sale's gain or loss, each term apart, for `Change`; or a sentence when there is none to show. */
export type GainLine = { kind: 'parts'; parts: { label: string; value: string }[] } | { kind: 'text'; text: string }

export const NOT_IN_TAX = 'Not in the tax estimate'

/** `Not in the tax estimate` beside a sale's gain, unless the gain line already says it. */
export function rowTaxNote(step: PickStep, gain: GainLine): string | null {
  if (step.tax_refused === null) return null
  return gain.kind === 'text' && gain.text === NOT_IN_TAX ? null : NOT_IN_TAX
}

export function gainLine(step: PickStep): GainLine {
  const terms = [
    { term: 'Short-term', value: step.short_gain },
    { term: 'Long-term', value: step.long_gain },
  ]
  if (terms.every((term) => term.value === null)) return { kind: 'text', text: step.tax_refused === null ? 'Tax not estimated' : NOT_IN_TAX }
  const parts = terms.flatMap(({ term, value }) => {
    if (value === null || new Big(value).round(0).eq(0)) return []
    return [{ label: `${term} ${new Big(value).lt(0) ? 'loss' : 'gain'}`, value }]
  })
  return parts.length === 0 ? { kind: 'text', text: 'No gain or loss' } : { kind: 'parts', parts }
}

export function chargesLine(step: PickStep): string | null {
  return step.charges === null ? null : `Charges about ${formatRupees(step.charges)}`
}

/** After a buy or add: the cash left from the sales, or the new money needed by this point. */
export function cashAfterLine(step: PickStep): { text: string; short: boolean } | null {
  if (step.cash_after === null) return null
  const after = new Big(step.cash_after)
  return after.lt(0)
    ? { text: `New money needed by here: about ${formatRupees(after.abs().toFixed(4))}`, short: true }
    : { text: `Cash left after this: about ${formatRupees(step.cash_after)}`, short: false }
}

/** `40 shares turn long-term on 12 Jan 2027. ...` Null when none turn within the plan's look ahead. */
export function longTermLine(step: PickStep): string | null {
  if (step.long_term_on === null || step.long_term_shares === null) return null
  const shares = formatShares(step.long_term_shares)
  const turn = new Big(step.long_term_shares).eq(1) ? 'turns' : 'turn'
  const its = new Big(step.long_term_shares).eq(1) ? 'its' : 'their'
  const saves =
    step.wait_saves === null || !new Big(step.wait_saves).round(0).gt(0)
      ? ''
      : ` At the plan’s prices, waiting until then would save about ${formatRupees(step.wait_saves)} of tax.`
  return `${shares} ${turn} long-term on ${formatIstDate(step.long_term_on)}. Sold after that, ${its} gain is taxed at 12.5% instead of 20%.${saves}`
}

function shouldHold(step: PickStep): string | null {
  if (step.groww_quantity === null || step.expected_quantity === null) return null
  return `Groww shows ${formatShares(step.groww_quantity)}. After this step you should hold ${formatShares(step.expected_quantity)}.`
}

/** A ticked step whose Groww count is not the one the step aims for. */
function tickedApart(step: PickStep): string | null {
  if (step.placed_at === null || step.groww_quantity === null || step.expected_quantity === null) return null
  if (new Big(step.groww_quantity).eq(step.expected_quantity)) return null
  return `You ticked this step. Groww shows ${formatShares(step.groww_quantity)}, and the plan aims for ${formatQuantity(new Big(step.expected_quantity).toFixed())}.`
}

/** What Groww shows of a step now, short, for the row. Null when there is nothing to say, or the row's size already says it. */
export function growwNote(step: PickStep | null): string | null {
  if (step === null) return null
  if (step.split_since !== null) {
    return step.placed_at === null ? null : `A split or bonus on ${formatIstDate(step.split_since)} changed the share count. This step’s count is from before it.`
  }
  const ticked = tickedApart(step)
  if (ticked !== null) return ticked
  if (step.groww_done) return 'Groww shows this step done.'
  if (step.groww_differs && step.shares_left === null) return shouldHold(step)
  return null
}

/** What Groww shows of a step now, in full, for the dialog. */
export function growwDetail(step: PickStep | null): string[] {
  if (step === null) return []
  if (step.split_since !== null) {
    return [
      `A split or bonus went ex on ${formatIstDate(step.split_since)}, around when this plan was built. Groww’s share count changes with it, and this step’s count is from before it.`,
      ...(step.groww_quantity === null ? [] : [`Groww shows ${formatShares(step.groww_quantity)} now.`]),
    ]
  }
  const ticked = tickedApart(step)
  if (ticked !== null) return [ticked]
  if (step.groww_done && step.groww_quantity !== null) return [`Groww shows this step done. You hold ${formatShares(step.groww_quantity)} now.`]
  if (step.groww_differs && step.shares_left === null) {
    const line = shouldHold(step)
    return line === null ? [] : [line]
  }
  return []
}

export const SUGGESTION_NOTE = 'This plan is a suggestion. You can do all of it, part of it or none. The fund list is weeks old when it arrives, and prices move.'

/** The word list at the foot of Today. */
export const WORDS: readonly { word: string; meaning: string }[] = [
  { word: 'Trim', meaning: 'Sell some shares because you hold more than the target share.' },
  { word: 'Add', meaning: 'Buy more shares of a stock you already own.' },
  { word: 'Keep', meaning: 'Leave a stock just below the list as it is. It is sold if it falls further.' },
  { word: 'Hold', meaning: 'Leave a stock on the list as it is, because you are close to its target share.' },
  { word: 'Scheme', meaning: 'One mutual fund that invests its investors’ money.' },
  { word: 'Rank', meaning: 'A stock’s place when stocks are ordered by how much the schemes hold. The 1st is held the most.' },
  { word: 'Target share', meaning: 'The part of your stock money the plan puts in one company.' },
]
