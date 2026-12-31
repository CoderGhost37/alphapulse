import Big from 'big.js'
import type { LiveView } from '../api/live'
import { changeBetween, istDateOf } from './format'
import { isTrading, sameBasis } from './shownPrice'

/** A stock or ETF he holds, or that Today has a call for. */
export interface Watched {
  isin: string
  symbol: string
  /** Its latest stored close. Null when there is none or it cannot be trusted, and then a fall is never told. */
  close: string | null
}

export interface LiveAlert {
  isin: string
  symbol: string
  price: string
  tradedAt: string
  /** The fall since the previous close in percent, once it is 8% or more. */
  fall: string | null
  circuit: 'upper' | 'lower' | null
}

const FALL_PCT = '-8'

/**
 * The names that fell 8% or more since the previous close or trade at a circuit limit, while the
 * calendar and NSE have the market open and the feed is live. A stock locked at its limit may trade rarely, so a trade
 * only has to be today's.
 */
export function liveAlerts(names: readonly Watched[], view: LiveView): LiveAlert[] {
  if (!isTrading(view)) return []
  const today = istDateOf(view.now)
  const seen = new Set<string>()
  const alerts: LiveAlert[] = []
  for (const { isin, symbol, close } of names) {
    const quote = view.quotes[`isin:${isin}`]
    if (seen.has(isin) || quote?.traded_at == null || istDateOf(quote.traded_at) !== today) continue
    seen.add(isin)
    const previous = quote.previous_close
    const fell =
      previous !== null &&
      new Big(previous).gt(0) &&
      close !== null &&
      sameBasis(quote, close) &&
      new Big(quote.price).minus(previous).times(100).div(previous).lte(FALL_PCT)
    if (!fell && quote.circuit === null) continue
    alerts.push({ isin, symbol, price: quote.price, tradedAt: quote.traded_at, fall: fell ? changeBetween(previous, quote.price).percent : null, circuit: quote.circuit })
  }
  return alerts
}
