import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AuthState } from '../api/auth'
import { fundPicks } from '../test/picks'
import { renderApp } from '../test/renderApp'

const UNTIL = '2026-11-24T21:30:00+05:30'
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
  ['/portfolio', 'Holdings'],
  ['/portfolio/tax', 'Tax'],
  ['/alerts', 'Alerts'],
  ['/rules', 'Rules'],
] as const
const OPEN = ['/picks', '/market', '/market/news', '/settings', '/settings/system', '/settings/advanced', '/watchlist', '/funds']

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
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

describe('a locked portfolio', () => {
  it.each(GATED)('shows the unlock card at %s and asks the api for nothing else', async (path, label) => {
    const api = stubApi(LOCKED)
    renderApp(path)

    expect(await screen.findByRole('heading', { level: 1, name: label })).toBeInTheDocument()
    const card = within(screen.getByRole('region', { name: 'Portfolio locked' }))
    expect(card.getByLabelText('Portfolio password')).toHaveAttribute('type', 'password')
    expect(card.getByRole('button', { name: 'Unlock' })).toBeDisabled()
    expect(document.title).toBe(`${label} · AlphaPulse`)
    expect(api.asked).toEqual([])
  })

  it.each(OPEN)('leaves %s open', async (path) => {
    stubApi(LOCKED)
    renderApp(path)

    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument()
    await waitFor(() => expect(mainNav().getByRole('link', { name: 'Today, locked' })).toBeInTheDocument())
    expect(screen.queryByRole('region', { name: 'Portfolio locked' })).not.toBeInTheDocument()
  })

  it('marks the sidebar entries that lead only to locked screens', async () => {
    stubApi(LOCKED)
    renderApp('/picks')

    const names = () =>
      mainNav()
        .getAllByRole('link')
        .map((link) => link.textContent)
    await waitFor(() =>
      expect(names()).toEqual(['Today, locked', 'Fund picks', 'Portfolio, locked', 'Market', 'Alerts, locked', 'Settings']),
    )
  })

  it('opens the screen once the portfolio password is right, and reads everything again', async () => {
    const user = userEvent.setup()
    const api = stubApi(LOCKED, { '/api/picks': fundPicks() })
    renderApp('/alerts')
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
    renderApp('/')

    await user.type(await screen.findByLabelText('Portfolio password'), 'a-guess')
    await user.click(screen.getByRole('button', { name: 'Unlock' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.getByLabelText('Portfolio password')).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(api.asked).toEqual(['POST /api/auth/portfolio/unlock'])
  })

  it('hides the parts of Settings and System that read the portfolio, without asking for them', async () => {
    const api = stubApi(LOCKED)
    const settings = renderApp('/settings')
    expect(await screen.findByRole('region', { name: 'Portfolio lock' })).toHaveTextContent('locked on this browser')
    expect(screen.getByRole('region', { name: 'Tax rules' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Tax profile' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Exit loads' })).not.toBeInTheDocument()
    settings.unmount()

    renderApp('/settings/system')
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
    renderApp('/picks')

    const table = within(await screen.findByRole('table', { name: 'October 2026 top 4 stocks' }))
    expect(table.getByRole('columnheader', { name: 'Last price' })).toBeInTheDocument()
    expect(table.queryByRole('columnheader', { name: 'You hold it' })).not.toBeInTheDocument()
  })
})

describe('an unlocked portfolio', () => {
  it('shows the screens, and locks again from Settings', async () => {
    const user = userEvent.setup()
    const api = stubApi(UNLOCKED)
    renderApp('/settings')
    const card = within(await screen.findByRole('region', { name: 'Portfolio lock' }))
    expect(card.getByText(/Unlocked on this browser until 24 Nov 2026, 21:30 IST\./)).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Tax profile' })).toBeInTheDocument()

    await user.click(card.getByRole('button', { name: 'Lock portfolio' }))

    expect(await card.findByLabelText('Portfolio password')).toBeInTheDocument()
    expect(api.asked).toContain('POST /api/auth/portfolio/lock')
    expect(screen.queryByRole('region', { name: 'Tax profile' })).not.toBeInTheDocument()
    expect(mainNav().getByRole('link', { name: 'Today, locked' })).toBeInTheDocument()
  })

})

describe('with no portfolio lock set', () => {
  it('shows every screen and says how to set one', async () => {
    const api = stubApi(NO_LOCK)
    renderApp('/settings')

    const card = await screen.findByRole('region', { name: 'Portfolio lock' })
    expect(card).toHaveTextContent('No portfolio lock is set, so anyone who logs in sees your portfolio.')
    expect(card).toHaveTextContent('uv run alphapulse auth set-portfolio-lock')
    expect(screen.getByRole('region', { name: 'Tax profile' })).toBeInTheDocument()
    await waitFor(() => expect(api.asked).toContain('GET /api/tax/profile'))
    expect(mainNav().getByRole('link', { name: 'Today' })).toBeInTheDocument()
  })
})
