import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type Today = Schemas['TodayOut']
export type TodayDay = Schemas['TodayDayOut']
export type TodayCall = TodayDay['calls'][number]
export type TodaySell = Schemas['TodaySellOut']
export type TodayTrim = Schemas['TodayTrimOut']
export type TodaySale = TodaySell | TodayTrim
export type TodayBuy = Schemas['TodayBuyOut']
export type TodayHold = Schemas['TodayHoldOut']
export type TodayNoCall = Schemas['TodayNoCallOut']
export type TodayFacts = Schemas['TodayFactsOut']
export type TodayTax = Schemas['TodayTaxOut']
export type TodayHedge = Schemas['TodayHedgeOut']
export type TodaySince = Schemas['TodaySinceOut']
export type DayWaiting = Schemas['DayWaiting']
export type SaleLater = Schemas['SaleLater']
export type BuyLater = Schemas['BuyLater']
export type NoCallWhy = Schemas['NoCallWhy']
export type CallState = Schemas['CallState']

export const TODAY = ['today'] as const

/**
 * Read again every five minutes while the page is open, and on focus, so the morning's calls
 * appear once the job builds them and each order shows done once Groww's next sync does.
 */
export function useToday() {
  return useQuery({
    queryKey: TODAY,
    refetchInterval: 5 * 60_000,
    queryFn: async (): Promise<Today> => {
      const { data, response } = await api.GET('/api/today')
      if (!data) throw new Error(`Today’s calls could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}
