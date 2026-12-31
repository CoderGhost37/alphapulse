import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { renderApp } from '../test/renderApp'

function healthResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

const SPEND = { month: '2026-11-01', spent_usd: '0.1494', cap_usd: '10', remaining_usd: '9.8506' }

// The other cards' readings, empty, so these tests see only health and spend.
const OTHER_CARDS: Record<string, unknown> = {
  '/api/auth/state': { password_set: true, authenticated: true },
  '/api/jobs': [],
  '/api/connections': { connections: [] },
  '/api/feed': { health: 'not_running', detail: null, next_at: null, status: null },
  '/api/calendar': {
    today: '2026-11-20',
    is_trading_day: true,
    market_open: false,
    today_session: null,
    next_session: { day: '2026-11-20', opens_at: '2026-11-20T09:15:00+05:30', closes_at: '2026-11-20T15:30:00+05:30', special: null },
    previous_trading_day: '2026-11-19',
    holiday_lists: [],
    days: [],
    warnings: [],
  },
  '/api/raw-artifacts': { artifacts: [], next_before: null },
  '/api/audit-log': { entries: [], next_before: null, entity_types: [] },
}

function otherCard(request: Request): Response | null {
  const path = new URL(request.url).pathname
  return path in OTHER_CARDS ? healthResponse(OTHER_CARDS[path]) : null
}

function stubFetch(...answers: (Response | Error)[]) {
  const fetchMock = vi.fn((request: Request) => {
    const other = otherCard(request)
    if (other) return Promise.resolve(other)
    if (new URL(request.url).pathname === '/api/extraction/spend') {
      return Promise.resolve(healthResponse(SPEND))
    }
    const next = answers.length > 1 ? answers.shift()! : answers[0]!
    return next instanceof Error ? Promise.reject(next) : Promise.resolve(next.clone())
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function healthRow(name: string) {
  const row = screen.getByRole('row', { name: new RegExp(`^${name}`) })
  return within(row)
}

describe('System screen health', () => {
  it('says it is checking while the first reading is on its way', () => {
    vi.stubGlobal('fetch', () => new Promise(() => {}))
    renderApp('/settings/system', { readAuth: true })
    const health = within(screen.getByRole('region', { name: 'API and database' }))
    expect(health.getByRole('status')).toHaveTextContent('Checking the API.')
  })

  it('shows a healthy api and database with the IST time of the check', async () => {
    const fetchMock = stubFetch(healthResponse({ status: 'ok', database: 'ok' }))
    renderApp('/settings/system', { readAuth: true })

    await waitFor(() => expect(healthRow('API').getByText('OK')).toBeInTheDocument())
    expect(healthRow('Database').getByText('OK')).toBeInTheDocument()
    expect(screen.getByText(/Checked at \d{2}:\d{2}:\d{2} IST\./)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    const paths = fetchMock.mock.calls.map(([request]) => new URL(request.url).pathname)
    expect(paths).toContain('/healthz')
  })

  it('shows a reachable api with a failing database as degraded, not as an outage', async () => {
    stubFetch(healthResponse({ status: 'degraded', database: 'error' }, 503))
    renderApp('/settings/system', { readAuth: true })

    await waitFor(() => expect(healthRow('API').getByText('Degraded')).toBeInTheDocument())
    expect(healthRow('Database').getByText('Error')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows an outage when the api cannot be reached', async () => {
    stubFetch(new TypeError('Failed to fetch'))
    renderApp('/settings/system', { readAuth: true })

    expect(await screen.findByRole('alert')).toHaveTextContent('The browser could not reach the API.')
    expect(healthRow('API').getByText('Unreachable')).toBeInTheDocument()
    expect(healthRow('Database').getByText('Unknown')).toBeInTheDocument()
    expect(screen.queryByText(/Checked at/)).not.toBeInTheDocument()
  })

  it('shows an outage when a proxy answers with an error and no health reading', async () => {
    stubFetch(new Response('', { status: 504 }))
    renderApp('/settings/system', { readAuth: true })

    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 504')
    expect(healthRow('API').getByText('Unreachable')).toBeInTheDocument()
  })

  it('recovers when the api comes back and the reader checks again', async () => {
    stubFetch(new TypeError('Failed to fetch'), healthResponse({ status: 'ok', database: 'ok' }))
    renderApp('/settings/system', { readAuth: true })
    await screen.findByRole('alert')

    await userEvent.click(screen.getByRole('button', { name: 'Check now' }))

    await waitFor(() => expect(healthRow('API').getByText('OK')).toBeInTheDocument())
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('does not present an old reading as current after the api goes away', async () => {
    stubFetch(healthResponse({ status: 'ok', database: 'ok' }), new TypeError('Failed to fetch'))
    renderApp('/settings/system', { readAuth: true })
    await waitFor(() => expect(healthRow('API').getByText('OK')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: 'Check now' }))

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/last good reading was at \d{2}:\d{2}:\d{2} IST/)
    expect(healthRow('API').getByText('Unreachable')).toBeInTheDocument()
    expect(screen.queryByText(/Checked at/)).not.toBeInTheDocument()
  })

  it('opens the calculation behind the status with its source and time', async () => {
    stubFetch(healthResponse({ status: 'ok', database: 'ok' }))
    renderApp('/settings/system', { readAuth: true })
    await waitFor(() => expect(healthRow('API').getByText('OK')).toBeInTheDocument())

    await userEvent.click(screen.getByRole('button', { name: /how was this calculated/i }))

    const dialog = screen.getByRole('dialog', { name: 'How was this calculated' })
    expect(within(dialog).getByText(/status = "ok" when the database check passes/)).toBeInTheDocument()
    expect(within(dialog).getAllByText(/GET \/healthz, as of .* IST/).length).toBe(2)
  })
})

describe('System screen parts not built', () => {
  it('shows no placeholder card or build item number', async () => {
    renderApp('/settings/system', { readAuth: true })
    await screen.findByRole('heading', { level: 1, name: 'System' })
    expect(screen.queryByText('Not available yet')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Item \d+$/)).not.toBeInTheDocument()
    for (const title of ['Rate limits', 'Reconciliation', 'Notification log']) expect(screen.queryByRole('region', { name: title })).not.toBeInTheDocument()
  })
})

describe('System screen OpenAI spend', () => {
  it('shows this month against the cap and saves a new cap', async () => {
    const user = userEvent.setup()
    const fetchMock = vi.fn(async (request: Request) => {
      const other = otherCard(request)
      if (other) return other
      const path = new URL(request.url).pathname
      if (path === '/api/extraction/cap') {
        return healthResponse({ ...SPEND, cap_usd: '25', remaining_usd: '24.8506' })
      }
      if (path === '/api/extraction/spend') return healthResponse(SPEND)
      return healthResponse({ status: 'ok', database: 'ok' })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderApp('/settings/system', { readAuth: true })

    const card = within(await screen.findByRole('region', { name: 'OpenAI spend' }))
    const figures = within(await card.findByLabelText('OpenAI spend this month'))
    expect(figures.getByText('US$0.1494')).toBeInTheDocument()
    await user.type(card.getByLabelText('New monthly cap (US$)'), '25')
    await user.click(card.getByRole('button', { name: 'Save cap' }))

    expect(await card.findByText('US$25.00')).toBeInTheDocument()
    const [saved] = fetchMock.mock.calls.map(([r]) => r).filter((r) => r.method === 'PUT')
    expect(await saved?.json()).toEqual({ monthly_usd: '25' })
  })
})

