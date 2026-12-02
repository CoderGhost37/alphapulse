import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type FundBacktestMonth = components['schemas']['FundBacktestMonth']
export type FundSelectionResult = components['schemas']['FundSelectionResult']

export function useFundBacktest() {
  return useQuery({
    queryKey: ['backtesting', 'funds'],
    queryFn: async () => {
      const { data, response } = await api.GET('/api/backtesting/funds')
      if (!data || !response.ok) throw new Error('The fund selection tests could not be loaded.')
      return data
    },
  })
}
