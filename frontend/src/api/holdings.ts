import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Holdings = components['schemas']['HoldingsOut']
export type Holding = components['schemas']['HoldingOut']
export type HoldingTotals = components['schemas']['HoldingTotalsOut']
export type HoldingAccount = components['schemas']['HoldingAccountOut']
export type WithoutLots = components['schemas']['WithoutLotsOut']
export type Xirr = components['schemas']['XirrOut']
export type HoldingLots = components['schemas']['HoldingLotsOut']
export type OpenLot = components['schemas']['OpenLotOut']
export type RealisedMatch = components['schemas']['RealisedMatchOut']
export type LotTerm = components['schemas']['LotTermOut']

/** Read from the ledger and the stored prices when asked, so it is read again whenever shown. */
export function useHoldings() {
  return useQuery({
    queryKey: ['holdings', 'all'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/holdings')
      if (error || !response.ok) throw new Error('The holdings could not be loaded.')
      return data
    },
  })
}

export function useHoldingLots(key: string | null, accountId: number | null) {
  return useQuery({
    queryKey: ['holdings', 'lots', key, accountId],
    enabled: key !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/holdings/{target}/lots', {
        params: { path: { target: key ?? '' }, query: accountId === null ? {} : { account_id: accountId } },
      })
      if (error || !response.ok) throw new Error('The lots could not be loaded.')
      return data
    },
  })
}
