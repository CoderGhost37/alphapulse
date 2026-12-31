import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AuthState } from '../api/auth'
import { fundPicks } from '../test/picks'
import { renderApp } from '../test/renderApp'

// Far ahead: an unlock past its deadline locks the screen.
const UNTIL = '2099-11-24T21:30:00+05:30'
const NO_LOCK: AuthState = {
  password_set: true,
  authenticated: true,
  portfolio_lock_set: false,
  portfolio_unlocked: false,
  unlocked_until: null,
}
const LOCKED: AuthState = { ...NO_LOCK, portfolio_lock_set: true }
const UNLOCKED: AuthState = { ...LOCKED, portfolio_unlocked: true, unlocked_until: UNTIL }

/** Every screen that shows the portfolio, by its address and heading. */
const GATED = [
  ['/', 'Today'],
  ['/overview', 'Overview'],
  ['/trend-20-today', 'Trend 20 Today'],
  ['/portfolio', 'Holdings'],
  ['/portfolio/tax', 'Tax'],
  ['/alerts', 'Alerts'],
  ['/rules', 'Rules'],
] as const
const OPEN = ['/picks', '/market', '/market/news', '/settings', '/settings/system', '/settings/advanced', '/watchlist', '/funds']

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function pendingResponse() {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => { resolve = done })
  return { promise, resolve }
}

interface Api {
  state: AuthState
  /** What the next unlock answers. On a 204 the state becomes unlocked. */
  unlock: Response
  /** Every request but the reads of the login state, as `METHOD path`. */
  asked: string[]
  sent: unknown[]
}

function stubApi(state: AuthState, answers: Record<string, unknown> = {}): Api {
  const api: Api = { state, unlock: new Response(null, { status: 204 }), asked: [], sent: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/auth/state') return json(api.state)
      api.asked.push(`${request.method} ${path}`)
      if (path === '/api/auth/portfolio/unlock') {
        api.sent.push(await request.json())
        if (api.unlock.status === 204) api.state = UNLOCKED
        return api.unlock
      }
      if (path === '/api/auth/portfolio/lock') {
        api.state = LOCKED
        return new Response(null, { status: 204 })
      }
      if (path in answers) return json(answers[path])
      return json({ detail: 'Not stubbed.' }, 404)
    }),
  )
  return api
}

function mainNav() {
  return within(screen.getByRole('navigation', { name: 'Main' }))
}

// The unlock of these tests runs to 21:30 IST that day.
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-24T10:00:00+05:30'))
})

afterEach(() => {
  vi.useRealTimers()
})

describe('a locked portfolio', () => {
  it.each(GATED)('shows the unlock card at %s and asks the api for nothing else', async (path, label) => {
    const api = stubApi(LOCKED)
    renderApp(path, { readAuth: true })

    expect(await screen.findByRole('heading', { level: 1, name: label })).toBeInTheDocument()
    const card = within(await screen.findByRole('region', { name: 'Portfolio locked' }))
    expect(card.getByLabelText('Portfolio password')).toHaveAttribute('type', 'password')
    expect(card.getByRole('button', { name: 'Unlock' })).toBeDisabled()
    expect(document.title).toBe(`${label} · AlphaPulse`)
    expect(api.asked).toEqual([])
  })

  it.each(OPEN)('leaves %s open', async (path) => {
    stubApi(LOCKED)
    renderApp(path, { readAuth: true })

    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument()
    await waitFor(() => expect(mainNav().getByRole('link', { name: 'Today, locked' })).toBeInTheDocument())
    expect(screen.queryByRole('region', { name: 'Portfolio locked' })).not.toBeInTheDocument()
  })

  it('marks the sidebar entries that lead only to locked screens', async () => {
    stubApi(LOCKED)
    renderApp('/picks', { readAuth: true })

    const names = () =>
      mainNav()
        .getAllByRole('link')
        .map((link) => link.textContent)
    await waitFor(() =>
      expect(names()).toEqual(['Today, locked', 'Trend 20 Today, locked', 'Overview, locked', 'Strategies', 'Backtesting', 'Mutual funds, locked', 'Portfolio, locked', 'Market', 'Alerts, locked', 'Settings']),
    )
  })

  it('shows loading feedback through the access check, unlock and first private read', async () => {
    const user = userEvent.setup()
    const access = pendingResponse()
    const unlock = pendingResponse()
    const alerts = pendingResponse()
    let checking = true
    const asked: string[] = []
    vi.stubGlobal('fetch', async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/auth/state') return checking ? access.promise : json(UNLOCKED)
      asked.push(path)
      if (path === '/api/auth/portfolio/unlock') return unlock.promise
      if (path === '/api/suggestions') return alerts.promise
      return json({ detail: 'Unavailable.' }, 503)
    })
    renderApp('/alerts', { readAuth: true })
    expect(await screen.findByText('Checking portfolio access.')).toBeInTheDocument()
    expect(asked).toEqual([])
    access.resolve(json(LOCKED))
    await user.type(await screen.findByLabelText('Portfolio password'), 'portfolio-password')
    await user.click(screen.getByRole('button', { name: 'Unlock' }))
    expect(screen.getByText('Unlocking the portfolio.')).toBeInTheDocument()
    expect(asked).toEqual(['/api/auth/portfolio/unlock'])
    checking = false
    unlock.resolve(new Response(null, { status: 204 }))
    expect(await screen.findByText('Loading the alerts.')).toBeInTheDocument()
    alerts.resolve(json({ counts: {}, suggestions: [] }))
    expect(await screen.findByText('No alerts yet')).toBeInTheDocument()
    expect(screen.queryByText('Loading the alerts.')).not.toBeInTheDocument()
  })

  it('opens the screen once the portfolio password is right, and reads everything again', async () => {
    const user = userEvent.setup()
    const api = stubApi(LOCKED, { '/api/picks': fundPicks() })
    renderApp('/alerts', { readAuth: true })
    const field = await screen.findByLabelText('Portfolio password')

    await user.type(field, 'the-portfolio-password')
    await user.click(screen.getByRole('button', { name: 'Unlock' }))

    await waitFor(() => expect(screen.queryByRole('region', { name: 'Portfolio locked' })).not.toBeInTheDocument())
    expect(api.sent).toEqual([{ password: 'the-portfolio-password' }])
    expect(api.asked[0]).toBe('POST /api/auth/portfolio/unlock')
    await waitFor(() => expect(api.asked).toContain('GET /api/suggestions'))
    expect(mainNav().getByRole('link', { name: 'Alerts' })).toBeInTheDocument()
  })

  it.each([
    [403, 'Wrong portfolio password.'],
    [429, 'Too many failed unlocks. Try again in 15 minutes.'],
  ])('shows what the api says on a %s and stays locked', async (status, detail) => {
    const user = userEvent.setup()
    const api = stubApi(LOCKED)
    api.unlock = json({ detail }, status)
    renderApp('/', { readAuth: true })

    await user.type(await screen.findByLabelText('Portfolio password'), 'a-guess')
    await user.click(screen.getByRole('button', { name: 'Unlock' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.getByLabelText('Portfolio password')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(api.asked).toEqual(['POST /api/auth/portfolio/unlock'])
  })

  it('hides the parts of Settings and System that read the portfolio, without asking for them', async () => {
    const api = stubApi(LOCKED)
    const settings = renderApp('/settings', { readAuth: true })
    expect(await screen.findByText(/The portfolio is locked on this browser/)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Tax rules' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Tax profile' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Exit loads' })).not.toBeInTheDocument()
    settings.unmount()

    renderApp('/settings/system', { readAuth: true })
    expect(await screen.findByRole('region', { name: 'Jobs' })).toBeInTheDocument()
    for (const name of ['Connections', 'Raw data', 'Audit log']) {
      expect(screen.queryByRole('region', { name })).not.toBeInTheDocument()
    }
    const locked = ['/api/tax/profile', '/api/exit-loads', '/api/connections', '/api/raw-artifacts', '/api/audit-log']
    expect(api.asked.filter((request) => locked.some((path) => request.endsWith(path)))).toEqual([])
  })

  it('drops the column that says which picks he holds', async () => {
    const picks = fundPicks()
    stubApi(LOCKED, { '/api/picks': { ...picks, picks: picks.picks.map((pick) => ({ ...pick, held: null })) } })
    renderApp('/picks', { readAuth: true })

    const table = within(await screen.findByRole('table', { name: 'October 2026 top 4 stocks' }))
    expect(table.getByRole('columnheader', { name: 'Last price' })).toBeInTheDocument()
    expect(table.queryByRole('columnheader', { name: 'You hold it' })).not.toBeInTheDocument()
  })
})

describe('a lock that could not be read', () => {
  const UNREAD = 'Whether the portfolio is locked could not be read, so it is not shown.'

  function stubUnread(answers: Record<string, unknown> = {}) {
    const asked: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        asked.push(path)
        return path in answers ? json(answers[path]) : json({ detail: 'Down.' }, 500)
      }),
    )
    return asked
  }

  it.each(GATED)('keeps %s closed and offers to try again', async (path, label) => {
    const asked = stubUnread()
    renderApp(path, { readAuth: true })
    expect(await screen.findByText(UNREAD)).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: label })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(asked.filter((one) => one !== '/api/auth/state')).toEqual([])
    // Showing the notice asks nothing again.
    expect(asked).toHaveLength(1)
  })

  it('never says in Settings that no lock is set', async () => {
    stubUnread()
    renderApp('/settings', { readAuth: true })
    expect(await screen.findByText(UNREAD)).toBeInTheDocument()
    expect(screen.queryByText(/No portfolio lock is set/)).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Tax profile' })).not.toBeInTheDocument()
  })

  it('shows no news, which would name what he holds', async () => {
    const NEWS = { sources: [], followed: [{ isin: 'INE1', symbol: 'HELDCO', name: 'Held', held: true, watched: false, candidate_state: null }], items: [], total: 0, next_offset: null }
    const asked = stubUnread({ '/api/news': NEWS })
    renderApp('/market/news', { readAuth: true })
    expect(await screen.findByText(UNREAD)).toBeInTheDocument()
    expect(asked).not.toContain('/api/news')

    // Once the lock is read, the news is asked for then, and answers as the api does while locked.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => json(new URL(request.url).pathname === '/api/auth/state' ? LOCKED : { ...NEWS, followed: [] })),
    )
    screen.getByRole('button', { name: 'Try again' }).click()
    expect(await screen.findByRole('region', { name: 'Feed' })).toBeInTheDocument()
    expect(screen.queryByText(/HELDCO/)).not.toBeInTheDocument()
  })

  it('leaves out which picks he holds, even when the api sent it', async () => {
    stubUnread({ '/api/picks': fundPicks() })
    renderApp('/picks', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'October 2026 top 4 stocks' }))
    expect(table.getByRole('columnheader', { name: 'Last price' })).toBeInTheDocument()
    expect(table.queryByRole('columnheader', { name: 'You hold it' })).not.toBeInTheDocument()
  })
})

describe('an unlocked portfolio', () => {
  it('shows the screens, and locks again from Settings', async () => {
    const user = userEvent.setup()
    const api = stubApi(UNLOCKED)
    renderApp('/settings', { readAuth: true })
    const card = within(await screen.findByRole('region', { name: 'Portfolio lock' }))
    expect(await card.findByText(/Unlocked on this browser until 24 Nov 2099, 21:30 IST\./)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Tax profile' })).toBeInTheDocument()

    await user.click(card.getByRole('button', { name: 'Lock portfolio' }))

    expect(await card.findByLabelText('Portfolio password')).toBeInTheDocument()
    expect(api.asked).toContain('POST /api/auth/portfolio/lock')
    expect(screen.queryByRole('region', { name: 'Tax profile' })).not.toBeInTheDocument()
    expect(mainNav().getByRole('link', { name: 'Today, locked' })).toBeInTheDocument()
    // Which is what tells the other tabs.
    expect(localStorage.getItem('alphapulse.portfolioLockedAt')).not.toBeNull()
  })

  it('counts as locked once its deadline has passed, whatever the api last said', async () => {
    const api = stubApi({ ...UNLOCKED, unlocked_until: '2026-11-23T21:30:00+05:30' })
    renderApp('/alerts', { readAuth: true })
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(api.asked).toEqual([])
  })
})

describe('a portfolio locked from another tab', () => {
  it.each(['/alerts', '/portfolio/tax'])('is hidden at %s, which has no live stream, within a minute', async (path) => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    vi.setSystemTime(new Date('2026-11-24T10:00:00+05:30'))
    const api = stubApi(UNLOCKED, { '/api/suggestions': { counts: {}, suggestions: [] } })
    const { queryClient } = renderApp(path)
    await waitFor(() => expect(api.asked.length).toBeGreaterThan(0))
    expect(screen.queryByRole('region', { name: 'Portfolio locked' })).not.toBeInTheDocument()

    api.state = LOCKED
    await act(() => vi.advanceTimersByTimeAsync(60_000))

    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    const kept = queryClient.getQueryCache().getAll().filter((query) => query.queryKey[0] !== 'auth' && query.state.data !== undefined)
    expect(kept.map((query) => query.queryKey)).toEqual([])
  })
})

describe('the sidebar foot', () => {
  function sidebar() {
    return within(screen.getByRole('complementary'))
  }

  it('offers Lock portfolio only while the portfolio is unlocked, and locks from there', async () => {
    const user = userEvent.setup()
    const api = stubApi(UNLOCKED)
    renderApp('/picks', { readAuth: true })

    await user.click(await sidebar().findByRole('button', { name: 'Lock portfolio' }))

    await waitFor(() => expect(mainNav().getByRole('link', { name: 'Today, locked' })).toBeInTheDocument())
    expect(api.asked).toContain('POST /api/auth/portfolio/lock')
    expect(sidebar().queryByRole('button', { name: 'Lock portfolio' })).not.toBeInTheDocument()
    expect(sidebar().queryByRole('button', { name: /unlock/i })).not.toBeInTheDocument()
    expect(sidebar().getByRole('button', { name: 'Log out' })).toBeInTheDocument()
  })

  it.each([
    ['locked', LOCKED],
    ['not set', NO_LOCK],
  ])('offers no Lock portfolio while the lock is %s', async (_, state) => {
    stubApi(state)
    renderApp('/settings/advanced', { readAuth: true })

    expect(await screen.findByRole('list', { name: 'Advanced screens' })).toBeInTheDocument()
    await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled())
    expect(sidebar().getByRole('button', { name: 'Log out' })).toBeInTheDocument()
    expect(sidebar().queryByRole('button', { name: 'Lock portfolio' })).not.toBeInTheDocument()
  })

  it('names both buttons in the icon rail', async () => {
    const user = userEvent.setup()
    stubApi(UNLOCKED)
    renderApp('/picks', { readAuth: true })
    await sidebar().findByRole('button', { name: 'Lock portfolio' })

    await user.click(screen.getByRole('button', { name: 'Collapse sidebar' }))

    for (const name of ['Lock portfolio', 'Log out']) {
      const button = sidebar().getByRole('button', { name })
      expect(button).toHaveAttribute('aria-label', name)
      expect(button).toHaveAttribute('title', name)
    }
  })

  it('says so when the lock did not take', async () => {
    const user = userEvent.setup()
    stubApi(UNLOCKED)
    renderApp('/picks', { readAuth: true })
    const button = await sidebar().findByRole('button', { name: 'Lock portfolio' })
    vi.mocked(fetch).mockImplementationOnce(async () => json({ detail: 'Down.' }, 500))

    await user.click(button)

    expect(await sidebar().findByRole('alert')).toHaveTextContent('Not locked: The api answered HTTP 500.')
    expect(sidebar().getByRole('button', { name: 'Lock portfolio' })).toBeInTheDocument()
  })

  it('offers both in the phone menu', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('innerWidth', 390)
    stubApi(UNLOCKED)
    renderApp('/picks', { readAuth: true })

    await user.click(screen.getByRole('button', { name: 'Menu' }))

    const menu = within(screen.getByRole('dialog', { name: 'Browse AlphaPulse' }))
    expect(await menu.findByRole('button', { name: 'Lock portfolio' })).toBeInTheDocument()
    expect(menu.getByRole('button', { name: 'Log out' })).toBeInTheDocument()
  })
})

describe('with no portfolio lock set', () => {
  it('shows every screen and says how to set one', async () => {
    const api = stubApi(NO_LOCK)
    renderApp('/settings', { readAuth: true })

    const card = await screen.findByRole('region', { name: 'Portfolio lock' })
    expect(await within(card).findByText(/No portfolio lock is set, so anyone who logs in sees your portfolio/)).toBeInTheDocument()
    expect(card).toHaveTextContent('uv run alphapulse auth set-portfolio-lock')
    expect(screen.getByRole('region', { name: 'Tax profile' })).toBeInTheDocument()
    await waitFor(() => expect(api.asked).toContain('GET /api/tax/profile'))
    expect(mainNav().getByRole('link', { name: 'Today' })).toBeInTheDocument()
  })
})
