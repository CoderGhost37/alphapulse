import { useInfiniteQuery, type InfiniteData } from '@tanstack/react-query'
import { showsPortfolio, usePortfolioAccess } from './auth'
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
 *
 * The api names what he holds while the portfolio shows. So nothing is asked before the lock is
 * known, what was read unlocked is kept apart from what is read locked, and an answer that names
 * holdings is refused while this browser is locked, as when its clock is ahead of the api's.
 */
export function useNews({ source, isin }: NewsFilter, { keepPrevious = false } = {}) {
  const access = usePortfolioAccess()
  const shows = showsPortfolio(access)
  return useInfiniteQuery<NewsPage, Error, InfiniteData<NewsPage, number>, readonly [string, string, string, boolean], number>({
    enabled: access !== 'unknown' && access !== 'unread',
    queryKey: ['news', source ?? '', isin ?? '', shows] as const,
    staleTime: 0,
    placeholderData: (previous, query) => (keepPrevious && query?.queryKey[3] === shows ? previous : undefined),
    initialPageParam: 0,
    queryFn: async ({ pageParam }): Promise<NewsPage> => {
      const query = {
        days: NEWS_DAYS,
        limit: PAGE_SIZE,
        offset: pageParam,
        ...(source ? { source } : {}),
        ...(isin ? { isin } : {}),
      }
      const { data, error, response } = await api.GET('/api/news', { params: { query } })
      if (error || !response.ok) throw new Error('The news could not be loaded.')
      // `held` is null in every answer the api gives a locked browser.
      if (!shows && data.followed.some((name) => name.held !== null)) {
        throw new Error('The news names what you hold, and the portfolio is locked here. Unlock it, or open this again in a few minutes.')
      }
      return data
    },
    getNextPageParam: (last) => last.next_offset,
  })
}
