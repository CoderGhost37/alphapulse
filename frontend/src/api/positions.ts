import { useQuery } from '@tanstack/react-query'
import { PORTFOLIO_LOCKED, api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type Positions = Schemas['PositionsOut']
export type Position = Schemas['PositionOut']
export type PositionTotals = Schemas['PositionTotalsOut']
export type PositionPrice = Schemas['PositionPriceOut']
export type PositionVersus = Schemas['PositionVersusOut']
export type PositionStop = Schemas['PositionStopOut']
export type PositionCall = Schemas['PositionCallOut']
export type PositionTax = Schemas['PositionTaxOut']
export type PositionMarket = Schemas['PositionMarketOut']

export const POSITIONS = ['positions'] as const

/** While a session is open the live prices are read again this often; nothing faster. */
export const LIVE_REFRESH_MS = 30_000
/** Outside a session the page still picks up the day's closes and Groww's next sync. */
export const CLOSED_REFRESH_MS = 5 * 60_000

/** Never sooner than this, so a browser clock ahead of the server's cannot make the page poll hard. */
const SOONEST_MS = 5_000

/** How long until the next read: 30 seconds while the market is open, else 5 minutes, or the open when that is sooner. */
export function refreshAfter(read: Positions | null | undefined, now: number = Date.now()): number {
  if (read == null) return CLOSED_REFRESH_MS
  if (read.market.open) return LIVE_REFRESH_MS
  const opens = Date.parse(read.market.next_opens_at) - now
  return Math.max(SOONEST_MS, Math.min(CLOSED_REFRESH_MS, opens))
}

/**
 * The data is null while the portfolio is locked: an unlock can end with the page open, and a null
 * reading replaces the cached holdings, so none stay on screen or come back on a later failure.
 */
export function usePositions() {
  return useQuery({
    queryKey: POSITIONS,
    // Read on every visit: an import or a confirmed split on another page changes the lots.
    staleTime: 0,
    refetchInterval: (query) => refreshAfter(query.state.data),
    queryFn: async (): Promise<Positions | null> => {
      const { data, error, response } = await api.GET('/api/positions')
      if (response.status === PORTFOLIO_LOCKED) return null
      if (error || !response.ok || !data) throw new Error(`GET /api/positions answered ${response.status}`)
      return data
    },
  })
}
