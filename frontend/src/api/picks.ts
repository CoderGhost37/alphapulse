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
export type PicksPlan = Schemas['PicksPlanOut']
export type PickStep = Schemas['PicksStepOut']
export type PlanWaiting = Schemas['PlanWaiting']
export type PlanRebuildRefused = Schemas['PicksRebuildRefusedOut']
export type PicksTracking = Schemas['PicksTrackingOut']
export type FundPicks = Schemas['FundPicksOut']
export type FundPick = Schemas['PicksPickOut']
export type PicksMover = Schemas['PicksMoverOut']

const TODAY = ['picks', 'today'] as const

export function usePicksToday() {
  return useQuery({
    queryKey: TODAY,
    queryFn: async (): Promise<PicksToday> => {
      const { data, response } = await api.GET('/api/picks/today')
      if (!data || !response.ok) throw new Error(`Today’s suggestions could not be loaded (HTTP ${response.status}).`)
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

export type FundConviction = Schemas['FundConvictionOut']
export type ConvictionRow = Schemas['ConvictionRowOut']
export type ConvictionMonth = Schemas['ConvictionMonthOut']
export type ConvictionStock = Schemas['ConvictionStockOut']
export type ConvictionScheme = Schemas['ConvictionSchemeOut']

/** A stored month of scheme changes, or `missing` when none is stored for the month. */
export type FundConvictionReading = { kind: 'list'; conviction: FundConviction } | { kind: 'missing'; detail: string }

/** The month's list, or the newest stored month's when `month` is null. */
export function useFundConviction(month: string | null) {
  return useQuery({
    queryKey: ['picks', 'conviction', month],
    queryFn: async (): Promise<FundConvictionReading> => {
      const { data, error, response } = await api.GET('/api/picks/conviction', { params: { query: month ? { month } : {} } })
      if (data) return { kind: 'list', conviction: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No fund scheme changes are stored for the month.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The bought more list could not be loaded (HTTP ${response.status}).`)
    },
  })
}

export function useConvictionStock(isin: string, month: string) {
  return useQuery({
    queryKey: ['picks', 'conviction', month, isin],
    queryFn: async (): Promise<ConvictionStock> => {
      const { data, response } = await api.GET('/api/picks/conviction/{isin}', { params: { path: { isin }, query: { month } } })
      if (!data || !response.ok) throw new Error(`The schemes could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}
