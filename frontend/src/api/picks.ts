import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type PicksToday = Schemas['PicksTodayOut']
export type PickAction = PicksToday['actions'][number]
export type ActionKind = PickAction['action']
export type Sizing = Schemas['PicksBuyOut']['sizing']
export type PickPrice = Schemas['PicksPriceOut']
export type PickSector = Schemas['PicksSectorOut']
export type PickNews = Schemas['PicksNewsOut']
export type PicksMonth = Schemas['PicksMonthOut']
export type PicksPortfolio = Schemas['PicksPortfolioOut']
export type PicksCounts = Schemas['PicksCountsOut']
export type FundPicks = Schemas['FundPicksOut']
export type FundPick = Schemas['PicksPickOut']
export type PicksMover = Schemas['PicksMoverOut']

export function usePicksToday() {
  return useQuery({
    queryKey: ['picks', 'today'],
    queryFn: async (): Promise<PicksToday> => {
      const { data, response } = await api.GET('/api/picks/today')
      if (!data || !response.ok) throw new Error(`Today's suggestions could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}

/** A stored month's list, or `missing` when no usable month is stored yet. */
export type FundPicksReading = { kind: 'list'; picks: FundPicks } | { kind: 'missing'; detail: string }

export function useFundPicks(month: string | null) {
  return useQuery({
    queryKey: ['picks', 'list', month],
    queryFn: async (): Promise<FundPicksReading> => {
      const { data, error, response } = await api.GET('/api/picks', { params: { query: month ? { month } : {} } })
      if (data) return { kind: 'list', picks: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No month of fund holdings is stored yet.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The fund list could not be loaded (HTTP ${response.status}).`)
    },
  })
}
