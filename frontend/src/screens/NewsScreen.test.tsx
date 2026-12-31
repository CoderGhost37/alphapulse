import { onlineManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { NewsItem, NewsPage } from '../api/news'
import { renderApp } from '../test/renderApp'

const SOURCES: NewsPage['sources'] = [
  { source: 'upstox', label: 'Upstox', url: null },
  { source: 'sebi', label: 'SEBI', url: 'https://www.sebi.gov.in/sebirss.xml' },
  { source: 'rbi_press_releases', label: 'RBI press releases', url: 'https://rbi.org.in/pressreleases_rss.xml' },
  { source: 'rbi_notifications', label: 'RBI notifications', url: 'https://rbi.org.in/notifications_rss.xml' },
  {
    source: 'pib_press_releases',
    label: 'PIB press releases',
    url: 'https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=3',
  },
]

const FOLLOWED: NewsPage['followed'] = [
  { isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries Ltd', held: true, watched: true, candidate_state: null },
  { isin: 'INE463V01026', symbol: 'ANANDRATHI', name: 'Anand Rathi Wealth Ltd', held: false, watched: true, candidate_state: 'watchlist' },
  { isin: 'INE596I01020', symbol: 'CAMS', name: 'Computer Age Management Services Ltd', held: false, watched: false, candidate_state: 'candidate' },
]

const RBI: NewsItem = {
  id: 3,
  source: 'rbi_press_releases',
  heading: 'RBI to conduct 4-day Variable Rate Repo (VRR) auction under LAF on November 23, 2026',
  summary: 'On a review of current and evolving liquidity conditions in the near term, it has been decided to conduct a VRR auction.',
  link: 'https://www.rbi.org.in/scripts/BS_PressReleaseDisplay.aspx?prid=64016',
  published_at: '2026-11-20T19:25:00+05:30',
  published_sent: true,
  fetched_at: '2026-11-20T23:15:00+05:30',
  names: [],
}

const UPSTOX: NewsItem = {
  id: 2,
  source: 'upstox',
  heading: 'Indian rupee at 7-month high against US dollar: How a stronger rupee impacts TCS',
  summary: 'A stronger rupee weighs on exporters.',
  link: 'https://upstox.com/news/market-news/stocks/indian-rupee-at-7-month-high',
  published_at: '2026-11-19T14:23:46+05:30',
  published_sent: true,
  fetched_at: '2026-11-20T23:00:00+05:30',
  names: [
    { isin: 'INE009A01021', symbol: 'INFY', name: 'Infosys Ltd' },
    { isin: 'INE467B01029', symbol: 'TCS', name: 'Tata Consultancy Services Ltd' },
  ],
}

const PIB: NewsItem = {
  id: 1,
  source: 'pib_press_releases',
  heading: 'NO CHANGE OF GUARD CEREMONY TOMORROW',
  summary: null,
  link: 'https://pib.gov.in/PressReleaseIframePage.aspx?PRID=2339364',
  published_at: '2026-11-19T10:15:00+05:30',
  published_sent: false,
  fetched_at: '2026-11-19T10:15:00+05:30',
  names: [],
}

function page(items: NewsItem[], overrides: Partial<NewsPage> = {}): NewsPage {
  return { items, total: items.length, next_offset: null, sources: SOURCES, followed: FOLLOWED, ...overrides }
}

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(answer: (query: URLSearchParams) => NewsPage) {
  const asked: URLSearchParams[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/news') {
        asked.push(url.searchParams)
        return json(answer(url.searchParams))
      }
      return new Response('not found', { status: 404 })
    }),
  )
  return asked
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('News', () => {
  it('lists items newest first with their source, IST time, summary, names and a safe outbound link', async () => {
    const asked = stubApi(() => page([RBI, UPSTOX, PIB]))
    renderApp('/market/news')

    const list = await screen.findByRole('list', { name: 'News items' })
    const items = within(list).getAllByRole('article')
    expect(items.map((item) => within(item).getByRole('heading').textContent)).toEqual([
      `${RBI.heading} (opens the source's page)`,
      `${UPSTOX.heading} (opens the source's page)`,
      `${PIB.heading} (opens the source's page)`,
    ])
    expect(items[0]).toHaveTextContent('RBI press releases · 20 Nov 2026, 19:25 IST')
    expect(items[0]).toHaveTextContent('On a review of current and evolving liquidity conditions')
    const link = within(items[0]!).getByRole('link', { name: /Variable Rate Repo/ })
    expect(link).toHaveAttribute('href', RBI.link)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    const names = within(items[1]!).getByRole('list', { name: 'Names' })
    expect(within(names).getByRole('link', { name: 'TCS' })).toHaveAttribute('href', '/dossier/INE467B01029')
    expect(items[2]).toHaveTextContent('PIB press releases · First seen 19 Nov 2026, 10:15 IST; the feed sends no time')
    expect(asked[0]?.get('days')).toBe('7')
    expect(screen.getByText('3 items, newest first.')).toBeInTheDocument()
  })

  it('says the news covers his holdings, the fund picks and the names he watches', async () => {
    stubApi(() => page([RBI, UPSTOX, PIB]))
    renderApp('/market/news')

    expect(
      await screen.findByText(
        'The last 7 days from Upstox for the stocks you hold, the fund picks and the names on your watchlist or in research, and from the official SEBI, RBI and PIB feeds. Headlines, summaries and links as each source sent them; AlphaPulse never fetches the articles.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText(/watchlist and candidates/)).not.toBeInTheDocument()
  })

  it('filters by source and by name, and keeps the filter in the address', async () => {
    const asked = stubApi((query) =>
      page(query.get('source') === 'upstox' || query.get('isin') ? [UPSTOX] : [RBI, UPSTOX, PIB]),
    )
    const user = userEvent.setup()
    const { router } = renderApp('/market/news')

    await screen.findByRole('list', { name: 'News items' })
    const sources = screen.getByRole('group', { name: 'Source' })
    expect(within(sources).getByRole('button', { name: 'All sources' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(within(sources).getByRole('button', { name: 'Upstox' }))
    expect(await screen.findByText('1 item, newest first.')).toBeInTheDocument()
    expect(asked.at(-1)?.get('source')).toBe('upstox')
    expect(router.state.location.search).toBe('?source=upstox')

    await user.click(within(sources).getByRole('button', { name: 'All sources' }))
    const name = screen.getByRole('combobox', { name: 'Name' })
    expect(within(name).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'All names and feeds',
      'RELIANCE (held, watchlist)',
      'ANANDRATHI (watchlist)',
      'CAMS (candidate)',
    ])
    await user.selectOptions(name, 'INE596I01020')
    expect(await screen.findByText('1 item, newest first.')).toBeInTheDocument()
    expect(asked.at(-1)?.get('isin')).toBe('INE596I01020')
    expect(asked.at(-1)?.has('source')).toBe(false)
    expect(router.state.location.search).toBe('?isin=INE596I01020')
  })

  it('says why the feed is empty and that nothing is followed', async () => {
    stubApi(() => page([], { followed: [] }))
    renderApp('/market/news')

    expect(await screen.findByText('No news in the last 7 days')).toBeInTheDocument()
    expect(screen.getByText(/The news jobs have stored nothing yet/)).toBeInTheDocument()
    expect(screen.getByText(/No name is held, on the watchlist or in research/)).toBeInTheDocument()
  })

  it('loads older items a page at a time', async () => {
    const asked = stubApi((query) =>
      query.get('offset') === '0' ? page([RBI], { total: 2, next_offset: 50 }) : page([PIB], { total: 2 }),
    )
    const user = userEvent.setup()
    renderApp('/market/news')

    await user.click(await screen.findByRole('button', { name: 'Show older items' }))
    const list = screen.getByRole('list', { name: 'News items' })
    expect(await within(list).findByText(PIB.heading)).toBeInTheDocument()
    expect(within(list).getAllByRole('article')).toHaveLength(2)
    expect(asked.map((query) => query.get('offset'))).toEqual(['0', '50'])
    expect(screen.queryByRole('button', { name: 'Show older items' })).not.toBeInTheDocument()
  })
})

describe('News and the portfolio lock', () => {
  const HELD_ONLY = page([UPSTOX], { followed: [{ isin: 'INE009A01021', symbol: 'INFY', name: 'Infosys Ltd', held: true, watched: false, candidate_state: null }] })

  function stubUnlocked() {
    const until = new Date(Date.now() + 60_000).toISOString()
    let asked = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        if (path === '/api/auth/state') return json({ password_set: true, authenticated: true, portfolio_lock_set: true, portfolio_unlocked: true, unlocked_until: until })
        asked += 1
        return json(HELD_ONLY)
      }),
    )
    return () => asked
  }

  it('drops the held names on a lock while offline, even those kept while a filter loads', async () => {
    const user = userEvent.setup()
    stubUnlocked()
    renderApp('/market/news', { readAuth: true })
    await screen.findByRole('option', { name: 'INFY (held)' })

    onlineManager.setOnline(false)
    try {
      await user.click(screen.getByRole('button', { name: 'SEBI' }))
      expect(screen.getByRole('option', { name: 'INFY (held)' })).toBeInTheDocument()
      act(() => void window.dispatchEvent(new StorageEvent('storage', { key: 'alphapulse.portfolioLockedAt', newValue: 'locked 1' })))
      await waitFor(() => expect(screen.queryByText(/INFY/)).not.toBeInTheDocument())
    } finally {
      onlineManager.setOnline(true)
    }
  })

  it('refuses an answer that names holdings once the unlock ran out by this clock', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'], shouldAdvanceTime: true })
    const asked = stubUnlocked()
    renderApp('/market/news', { readAuth: true })
    await screen.findByRole('option', { name: 'INFY (held)' })
    const before = asked()

    await act(() => vi.advanceTimersByTimeAsync(62_000))
    expect(await screen.findByText(/the portfolio is locked here/)).toBeInTheDocument()
    expect(asked()).toBeGreaterThan(before)
    expect(screen.queryByText(/INFY/)).not.toBeInTheDocument()
  })
})
