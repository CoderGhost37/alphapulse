import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type NewsPage = components['schemas']['NewsPageOut']
export type NewsItem = components['schemas']['NewsItemOut']
export type NewsSource = components['schemas']['NewsSource']
export type NewsSourceInfo = components['schemas']['NewsSourceOut']
export type NewsFollowed = components['schemas']['NewsFollowedOut']

/** The plan's feed shows the last 7 days. */
export const NEWS_DAYS = 7
const PAGE_SIZE = 50

export interface NewsFilter {
  source: NewsSource | null
  isin: string | null
}

/**
 * Stored items newest first, a page at a time. Read again whenever shown, as the jobs add items
 * through the day. With `keepPrevious` the last filter's items stay while another's load, so the
 * filters stay on screen.
 */
export function useNews({ source, isin }: NewsFilter, { keepPrevious = false } = {}) {
  return useInfiniteQuery({
    queryKey: ['news', source ?? '', isin ?? ''],
    staleTime: 0,
    placeholderData: keepPrevious ? keepPreviousData : undefined,
    initialPageParam: 0,
    queryFn: async ({ pageParam }) => {
      const query = {
        days: NEWS_DAYS,
        limit: PAGE_SIZE,
        offset: pageParam,
        ...(source ? { source } : {}),
        ...(isin ? { isin } : {}),
      }
      const { data, error, response } = await api.GET('/api/news', { params: { query } })
      if (error || !response.ok) throw new Error('The news could not be loaded.')
      return data
    },
    getNextPageParam: (last) => last.next_offset,
  })
}

/**
 * The newest Upstox items of the last 7 days. Upstox's news is fetched only for names held,
 * watched or in research, so these are about those names; the official feeds are left out.
 */
export function useHeadlines(limit: number) {
  return useQuery({
    queryKey: ['news', 'headlines', limit],
    staleTime: 0,
    queryFn: async () => {
      const query = { days: NEWS_DAYS, source: 'upstox' as const, limit }
      const { data, error, response } = await api.GET('/api/news', { params: { query } })
      if (error || !response.ok) throw new Error('The headlines could not be loaded.')
      return data
    },
  })
}
