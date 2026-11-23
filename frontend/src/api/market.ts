import { useQuery } from '@tanstack/react-query'
import type { StoredClose } from '../lib/shownPrice'
import { api } from './client'
import type { components } from './schema'

export type MarketStrip = components['schemas']['StripOut']
export type StripIndex = components['schemas']['StripIndexOut']
export type StripFlow = components['schemas']['StripFlowOut']
export type FlowDay = components['schemas']['FlowDayOut']
export type FlowFigure = components['schemas']['FlowFigureOut']
export type MarketFlows = components['schemas']['FlowsOut']

/** An index's latest stored close, for `useShownPrice`. */
export function indexClose(index: StripIndex): StoredClose | null {
  return index.day === null || index.close === null ? null : { close: index.close, day: index.day }
}

export const PARTICIPANT_LABELS: Record<StripFlow['participant'], string> = {
  fii: 'FII',
  dii: 'DII',
}

/** Read from the stored bars and figures when asked, so it is read again whenever shown. */
export function useMarketStrip() {
  return useQuery({
    queryKey: ['market', 'strip'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/market/strip')
      if (error || !response.ok) throw new Error('The market strip could not be loaded.')
      return data
    },
  })
}

export function useMarketFlows(days: number) {
  return useQuery({
    queryKey: ['market', 'flows', days],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/market/flows', { params: { query: { days } } })
      if (error || !response.ok) throw new Error('The FII and DII flows could not be loaded.')
      return data
    },
  })
}
