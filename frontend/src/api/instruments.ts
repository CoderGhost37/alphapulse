import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Etf = components['schemas']['EtfOut']
export type TrackedClass = components['schemas']['TrackIn']['asset_class']

const ETFS = ['instruments', 'etfs'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useEtfs() {
  return useQuery({
    queryKey: ETFS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/instruments/etfs')
      if (error || !response.ok) throw new Error('The ETFs could not be loaded.')
      return data
    },
  })
}

/** Tracking changes what the watchlist can take, so both are read again. */
function useTrackingChange<Input>(write: (input: Input) => Promise<void>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ETFS }),
        queryClient.invalidateQueries({ queryKey: ['watchlist'] }),
      ]),
  })
}

export function useTrackEtf() {
  return useTrackingChange(async ({ isin, asset_class }: { isin: string; asset_class: TrackedClass }) => {
    const { error, response } = await api.PUT('/api/instruments/{isin}/tracking', {
      params: { path: { isin } },
      body: { asset_class },
    })
    if (error || !response.ok) throw refusal(error, 'The ETF could not be tracked.')
  })
}

export function useUntrackEtf() {
  return useTrackingChange(async (isin: string) => {
    const { error, response } = await api.DELETE('/api/instruments/{isin}/tracking', { params: { path: { isin } } })
    if (error || !response.ok) throw refusal(error, 'The ETF could not be untracked.')
  })
}
