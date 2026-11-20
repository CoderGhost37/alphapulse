import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Watchlist = components['schemas']['WatchlistOut']
export type WatchlistRow = components['schemas']['WatchlistRowOut']
export type WatchlistBook = components['schemas']['WatchlistBook']
export type Prices = components['schemas']['PricesOut']
export type PriceChange = components['schemas']['ChangeOut']
export type Indicator = components['schemas']['IndicatorOut']
export type IndicatorWorking = components['schemas']['WorkingOut']
export type Watchable = components['schemas']['WatchableOut']

const WATCHLIST = ['watchlist'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** Read from the bars stored when asked, so it is read again whenever it is shown. */
export function useWatchlist() {
  return useQuery({
    queryKey: [...WATCHLIST, 'rows'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/watchlist')
      if (error || !response.ok) throw new Error('The watchlist could not be loaded.')
      return data
    },
  })
}

export function useWatchable(enabled: boolean) {
  return useQuery({
    queryKey: [...WATCHLIST, 'instruments'],
    enabled,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/watchlist/instruments')
      if (error || !response.ok) throw new Error('The instruments could not be loaded.')
      return data
    },
  })
}

/** A change moves a name on the watchlist and may change what can be added, so both are read again. */
function useChange<Input>(write: (input: Input) => Promise<void>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: WATCHLIST }),
  })
}

export function useAddToWatchlist() {
  return useChange(async (body: { isin: string; book: WatchlistBook; note: string }) => {
    const { error, response } = await api.POST('/api/watchlist', { body })
    if (error || !response.ok) throw refusal(error, 'The name could not be added.')
  })
}

export function useEditWatchlistEntry() {
  return useChange(async ({ isin, ...body }: { isin: string; book?: WatchlistBook; note?: string }) => {
    const { error, response } = await api.PATCH('/api/watchlist/{isin}', { params: { path: { isin } }, body })
    if (error || !response.ok) throw refusal(error, 'The change could not be saved.')
  })
}

export function useRemoveFromWatchlist() {
  return useChange(async (isin: string) => {
    const { error, response } = await api.DELETE('/api/watchlist/{isin}', { params: { path: { isin } } })
    if (error || !response.ok) throw refusal(error, 'The name could not be removed.')
  })
}
