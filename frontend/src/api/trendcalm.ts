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
export type TrendCalmPool = Schemas['TrendCalmPoolOut']
export type TrendCalmOil = Schemas['TrendCalmOilOut']

/** The rules the backend's `trendcalm.rule.RULES` holds, by key, with the name each page opens under. */
export const RULE_NAMES = { trend20: 'Trend 20', midcap20: 'Midcap Trend 20' } as const
export type RuleKey = keyof typeof RULE_NAMES
export const TREND20: RuleKey = 'trend20'

export type TrendCalmReading = { kind: 'page'; page: TrendCalm } | { kind: 'missing'; detail: string }

export function useTrendCalm(rule: RuleKey = TREND20) {
  return useQuery({
    queryKey: ['trendcalm', rule],
    queryFn: async (): Promise<TrendCalmReading> => {
      const { data, error, response } = await api.GET('/api/trendcalm', { params: { query: { rule } } })
      if (data) return { kind: 'page', page: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No run of the rule is stored yet.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The ${RULE_NAMES[rule]} page could not be loaded (HTTP ${response.status}).`)
    },
  })
}

/** What a rule's latest review means for his Groww holdings and `budget`. A POST, so the amount stays out of the address. */
export function useTrendCalmAdvice(budget: string | null, rule: RuleKey = TREND20) {
  return useQuery({
    queryKey: ['trendcalm', 'advice', rule, budget],
    enabled: budget !== null,
    // Sizes last only so long, so a tab coming back reads them again.
    refetchOnWindowFocus: 'always',
    queryFn: async (): Promise<TrendCalmAdvice> => {
      const { data, response } = await api.POST('/api/trendcalm/advice', { body: { budget: budget ?? '', rule } })
      if (!data || !response.ok) throw new Error(`What to do could not be worked out (HTTP ${response.status}).`)
      return data
    },
  })
}
