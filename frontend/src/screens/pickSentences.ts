import Big from 'big.js'
import type { ActionKind, PickAction } from '../api/picks'

// What the monthly Fund picks plan says of a stock, for Trend 20 Today to set beside its own
// word. Each function switches over the whole union, so a new action or sizing kind fails to
// compile.

export type ActionOf<K extends ActionKind> = Extract<PickAction, { action: K }>

const ACTION_TAG: Record<ActionKind, string> = {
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

/** What the monthly Fund picks plan says of a stock, for Trend 20 Today to set beside its own word. */
export function todaySays(action: PickAction | null): string {
  if (action === null) return 'The Fund picks plan names no action for it.'
  if (stepDone(action))
    return `The Fund picks plan’s ${ACTION_TAG[action.action].toLowerCase()} is done in Groww, ${holdsNow(action) ? 'so it holds it now' : 'and you hold none now'}.`
  switch (action.action) {
    case 'sell':
      return 'The Fund picks plan says sell all of it: the fund list no longer names it.'
    case 'trim':
      return 'The Fund picks plan says trim it: you hold more than its share of the fund list.'
    case 'buy':
      switch (action.sizing.kind) {
        case 'shares':
          return 'The Fund picks plan says buy it: it is on the fund list.'
        case 'below_one_share':
          return 'The Fund picks plan cannot buy it: one share costs more than its share of your money.'
        case 'no_price':
          return 'The Fund picks plan names it on the fund list, but has no price to size a buy from yet.'
        case 'no_budget':
          return 'The Fund picks plan names it on the fund list, but has no share count for it yet.'
      }
    case 'add':
      return 'The Fund picks plan says add to it: you hold less than its share of the fund list.'
    case 'hold':
      return 'The Fund picks plan says hold it.'
    case 'keep':
      return 'The Fund picks plan keeps it as it is: it ranks just outside the fund list.'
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
