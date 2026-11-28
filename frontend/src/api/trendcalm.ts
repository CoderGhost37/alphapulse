import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type TrendCalm = Schemas['TrendCalmOut']
export type TrendCalmMember = Schemas['TrendCalmMemberOut']
export type TrendCalmRecord = Schemas['TrendCalmRecordOut']
export type TrendCalmLeaver = Schemas['TrendCalmLeaverOut']
export type TrendCalmAdvice = Schemas['TrendCalmAdviceOut']
export type TrendCalmBuy = Schemas['TrendCalmBuyOut']
export type TrendCalmHeld = Schemas['TrendCalmHeldOut']
export type TrendCalmLeft = Schemas['TrendCalmLeftOut']
export type TrendCalmReason = Schemas['TrendCalmReasonOut']
export type TrendCalmOwn = Schemas['TrendCalmOwnOut']

export type TrendCalmReading = { kind: 'page'; page: TrendCalm } | { kind: 'missing'; detail: string }

export function useTrendCalm() {
  return useQuery({
    queryKey: ['trendcalm'],
    queryFn: async (): Promise<TrendCalmReading> => {
      const { data, error, response } = await api.GET('/api/trendcalm')
      if (data) return { kind: 'page', page: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No run of the rule is stored yet.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The Trend 20 page could not be loaded (HTTP ${response.status}).`)
    },
  })
}

/** What the latest review means for his Groww holdings and `budget`. A POST, so the amount stays out of the address. */
export function useTrendCalmAdvice(budget: string | null) {
  return useQuery({
    queryKey: ['trendcalm', 'advice', budget],
    enabled: budget !== null,
    // Sizes last only so long, so a tab coming back reads them again.
    refetchOnWindowFocus: 'always',
    queryFn: async (): Promise<TrendCalmAdvice> => {
      const { data, response } = await api.POST('/api/trendcalm/advice', { body: { budget: budget ?? '' } })
      if (!data || !response.ok) throw new Error(`What to do could not be worked out (HTTP ${response.status}).`)
      return data
    },
  })
}
