import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { loginPath, safeNext } from '../api/auth'
import { CSRF_HEADER } from '../api/client'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } })
}

interface Fake {
  passwordSet: boolean
  loggedIn: boolean
  /** Answers to POST /api/auth/login, in order. A 204 logs in unless `keepsCookie` is false. */
  logins: Response[]
  keepsCookie: boolean
}

/** A fake api with a session: protected routes answer 401 until the fake is logged in. */
function stubApi(overrides: Partial<Fake> = {}) {
  const fake: Fake = { passwordSet: true, loggedIn: false, logins: [], keepsCookie: true, ...overrides }
  const fetchMock = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname
    if (path === '/api/auth/state') {
      return json({ password_set: fake.passwordSet, authenticated: fake.loggedIn })
    }
    if (path === '/api/auth/login' && request.method === 'POST') {
      const answer = fake.logins.shift() ?? new Response(null, { status: 204 })
      if (answer.status === 204 && fake.keepsCookie) fake.loggedIn = true
      return answer
    }
    if ((path === '/api/auth/logout' || path === '/api/auth/logout-everywhere') && request.method === 'POST') {
      fake.loggedIn = false
      return new Response(null, { status: 204 })
    }
    if (path === '/healthz') return json({ status: 'ok', database: 'ok' })
    if (!fake.loggedIn) return json({ detail: 'Log in to continue.' }, 401)
    if (path === '/api/jobs') return json([])
    if (path === '/api/raw-artifacts') return json({ artifacts: [], next_before: null })
    if (path === '/api/audit-log') return json({ entries: [], next_before: null, entity_types: [] })
    if (path === '/api/extraction/spend') {
      return json({ month: '2026-11-01', spent_usd: '0', cap_usd: '10', remaining_usd: '10' })
    }
    return json({ detail: 'not in this fake' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const requests = () => fetchMock.mock.calls.map(([request]) => request)
  return { fake, requests }
}

async function logIn(password = 'test-password-not-real') {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Password'), password)
  await user.click(screen.getByRole('button', { name: 'Log in' }))
  return user
}

describe('login screen', () => {
  it('is where a logged-out visit goes, and it returns to the page asked for', async () => {
    const { requests } = stubApi()
    const { router } = renderApp('/journal?tab=all', { readAuth: true })

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent('/journal?tab=all')}`)
    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()

    await logIn()

    await waitFor(() => expect(router.state.location.pathname).toBe('/journal'))
    expect(router.state.location.search).toBe('?tab=all')
    const login = requests().find((r) => new URL(r.url).pathname === '/api/auth/login')!
    expect(await login.clone().json()).toEqual({ password: 'test-password-not-real' })
  })

  it('sends the CSRF header with every request', async () => {
    const { requests } = stubApi()
    renderApp('/login', { readAuth: true })

    await logIn()

    await waitFor(() => expect(requests().some((r) => r.method === 'POST')).toBe(true))
    for (const request of requests()) expect(request.headers.get(CSRF_HEADER)).toBe('1')
  })

  it('shows a wrong password and keeps the form', async () => {
    stubApi({ logins: [json({ detail: 'Wrong password.' }, 401)] })
    const { router } = renderApp('/login', { readAuth: true })

    await logIn('guess-number-one')

    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong password.')
    expect(screen.getByLabelText('Password')).toHaveAttribute('aria-invalid', 'true')
    expect(router.state.location.pathname).toBe('/login')
  })

  it('shows the lock-out with the time left', async () => {
    stubApi({
      logins: [json({ detail: 'Too many failed logins. Try again in 15 minutes.' }, 429, { 'retry-after': '900' })],
    })
    renderApp('/login', { readAuth: true })

    await logIn('guess-number-five')

    expect(await screen.findByRole('alert')).toHaveTextContent('Too many failed logins. Try again in 15 minutes.')
  })

  it('says what to run when no password is set, and offers no form', async () => {
    stubApi({ passwordSet: false })
    const { router } = renderApp('/settings/system', { readAuth: true })

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    const notice = await screen.findByRole('alert')
    expect(notice).toHaveTextContent('No password is set yet')
    expect(notice).toHaveTextContent('uv run alphapulse auth set-password')
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  })

  it('says so when the browser did not keep the cookie, instead of looping', async () => {
    stubApi({ keepsCookie: false })
    const { router } = renderApp('/login', { readAuth: true })

    await logIn()

    expect(await screen.findByRole('alert')).toHaveTextContent('did not keep the session cookie')
    expect(screen.getByRole('alert')).toHaveTextContent('AUTH_COOKIE_SECURE=false')
    expect(router.state.location.pathname).toBe('/login')
  })

  it('never sends the browser to another site after logging in', async () => {
    stubApi()
    const { router } = renderApp(`/login?next=${encodeURIComponent('//evil.example/x')}`, { readAuth: true })

    await logIn()

    await waitFor(() => expect(router.state.location.pathname).toBe('/'))
  })

  it('goes straight on when already logged in', async () => {
    stubApi({ loggedIn: true })
    const { router } = renderApp('/login?next=%2Fsettings%2Fsystem', { readAuth: true })

    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/system'))
  })
})

describe('a session that ends while the app is open', () => {
  it('sends a 401 to the login screen and back to the same page after logging in', async () => {
    const { fake } = stubApi({ loggedIn: true })
    const { router } = renderApp('/journal', { readAuth: true })
    await screen.findByRole('heading', { name: 'Journal', level: 1 })

    fake.loggedIn = false
    await router.navigate('/settings/system')

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toBe('?next=%2Fsettings%2Fsystem')
    await logIn()
    await waitFor(() => expect(router.state.location.pathname).toBe('/settings/system'))
  })
})

describe('logging out', () => {
  it('logs out from the sidebar and lands on the login screen', async () => {
    const user = userEvent.setup()
    const { requests } = stubApi({ loggedIn: true })
    const { router } = renderApp('/journal', { readAuth: true })
    const sidebar = screen.getByRole('complementary')

    await user.click(within(sidebar).getByRole('button', { name: 'Log out' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(requests().some((r) => r.method === 'POST' && new URL(r.url).pathname === '/api/auth/logout')).toBe(true)
  })

  it('logs out everywhere from the System screen', async () => {
    const user = userEvent.setup()
    const { requests } = stubApi({ loggedIn: true })
    const { router } = renderApp('/settings/system', { readAuth: true })
    const card = within(await screen.findByRole('region', { name: 'Sessions' }))

    await user.click(card.getByRole('button', { name: 'Log out everywhere' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    const ended = requests().filter((r) => new URL(r.url).pathname === '/api/auth/logout-everywhere')
    expect(ended.map((r) => r.method)).toEqual(['POST'])
  })
})

describe('where to return after logging in', () => {
  it('keeps a path inside the app and refuses anything else', () => {
    expect(safeNext('/settings/system?tab=jobs')).toBe('/settings/system?tab=jobs')
    for (const unsafe of [null, '', 'https://evil.example', '//evil.example', '/\\evil.example', 'system', '/login', '/login?next=%2F']) {
      expect(safeNext(unsafe)).toBe('/')
    }
    expect(loginPath('/')).toBe('/login')
    expect(loginPath('/sectors?code=banks')).toBe('/login?next=%2Fsectors%3Fcode%3Dbanks')
  })
})
