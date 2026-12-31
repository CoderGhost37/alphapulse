import Big from 'big.js'
import type { Holding, Holdings, HoldingTotals, WithoutLots } from '../api/holdings'
import type { LiveView } from '../api/live'
import { sameBasis, shownPrice, type Shown } from './shownPrice'

type Trade = Exclude<Shown, { kind: 'close' }>

/** A row valued at the feed's price when `live` is set, else at the stored one. */
export type LiveHolding = Holding & { live?: Trade }
export type LiveWithoutLots = WithoutLots & { live?: Trade }

export interface LiveHoldings extends Omit<Holdings, 'accounts'> {
  accounts: (Omit<Holdings['accounts'][number], 'holdings' | 'without_lots'> & { holdings: LiveHolding[]; without_lots: LiveWithoutLots[] })[]
  /** How many rows are at the feed's price. */
  live: number
}

const HUNDRED = new Big(100)

/** As the api rounds a value and a percent. */
function places4(value: Big): string {
  return value.round(4, Big.roundHalfEven).toFixed(4)
}

function percentOf(part: Big, whole: Big): string | null {
  return whole.eq(0) ? null : places4(part.times(HUNDRED).div(whole))
}

/** The feed's price for a row, or null to keep the stored one: a fund, a sold holding, no newer trade, or prices not known to compare, as after a split or bonus. */
function trade(row: Holding | WithoutLots, view: LiveView): Trade | null {
  if (row.isin === null || row.value === null || row.price?.kind !== 'close' || new Big(row.quantity).eq(0)) return null
  if ('pending_actions' in row && row.pending_actions.length > 0) return null
  const quote = view.quotes[`isin:${row.isin}`]
  if (quote === undefined || !sameBasis(quote, row.price.value)) return null
  const shown = shownPrice({ close: row.price.value, day: row.price.day }, quote, view.feed)
  return shown === null || shown.kind === 'close' ? null : shown
}

function repriced<Row extends Holding | WithoutLots>(row: Row, view: LiveView): Row & { live?: Trade } {
  const live = trade(row, view)
  if (live === null || row.price === null) return row
  const value = places4(new Big(row.quantity).times(live.price))
  return Object.assign({}, row, { live, value, price: { ...row.price, value: live.price, stale: null } })
}

function gained(holding: LiveHolding): LiveHolding {
  if (holding.live === undefined || holding.value === null) return holding
  const gain = new Big(holding.value).minus(holding.invested)
  return { ...holding, gain: places4(gain), gain_percent: percentOf(gain, new Big(holding.invested)) }
}

/** The change in worth from the stored rows to the repriced ones. */
function moved(before: readonly { value: string | null }[], after: readonly { value: string | null }[]): Big {
  return after.reduce((sum, row, i) => sum.plus(row.value ?? 0).minus(before[i].value ?? 0), new Big(0))
}

function retotalled(totals: HoldingTotals, held: Big, unlotted: Big): HoldingTotals {
  const without_lots_value = places4(new Big(totals.without_lots_value).plus(unlotted))
  if (totals.value === null) return { ...totals, without_lots_value }
  const value = new Big(totals.value).plus(held)
  const gain = value.minus(totals.priced_invested)
  return { ...totals, without_lots_value, value: places4(value), gain: places4(gain), gain_percent: percentOf(gain, new Big(totals.priced_invested)) }
}

/**
 * The holdings with each value, gain and weight worked out again at the feed's prices, from the
 * stored quantity and invested cost. XIRR, income and realised gains stay as read.
 */
export function atLivePrices(read: Holdings, view: LiveView): LiveHoldings {
  let live = 0
  let held = new Big(0)
  let unlotted = new Big(0)
  const accounts = read.accounts.map((account) => {
    const holdings = account.holdings.map((h) => gained(repriced(h, view)))
    const without_lots = account.without_lots.map((h) => repriced(h, view))
    const heldMove = moved(account.holdings, holdings)
    const unlottedMove = moved(account.without_lots, without_lots)
    live += [...holdings, ...without_lots].filter((row) => row.live !== undefined).length
    held = held.plus(heldMove)
    unlotted = unlotted.plus(unlottedMove)
    return { ...account, holdings, without_lots, totals: retotalled(account.totals, heldMove, unlottedMove) }
  })
  if (live === 0) return { ...read, live }
  const totals = retotalled(read.totals, held, unlotted)
  const whole = totals.value === null ? null : new Big(totals.value)
  return {
    ...read,
    live,
    totals,
    accounts: accounts.map((account) => ({
      ...account,
      holdings: account.holdings.map((h) => (whole === null || h.value === null ? h : { ...h, weight: percentOf(new Big(h.value), whole) })),
    })),
  }
}
