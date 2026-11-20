import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createQueryClient } from '../api/queryClient'
import type { Connection, ConnectionState, Job } from '../api/system'
import { ConnectionsCard } from './ConnectionsCard'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function upstox(overrides: Partial<Connection>): Connection {
  return {
    provider: 'upstox',
    state: 'ok',
    checked_at: '2026-11-20T07:00:00+05:30',
    expires_at: '2027-09-03T03:30:00+05:30',
    days_left: 287,
    http_status: 200,
    detail: null,
    check_job: 'upstox_token_check',
    waits_for: null,
    ...overrides,
  }
}

const GROWW: Connection = {
  provider: 'groww',
  state: 'not_built',
  checked_at: null,
  expires_at: null,
  days_left: null,
  http_status: null,
  detail: null,
  check_job: null,
  waits_for: 'The Groww login test (Phase 0 item 2), which needs the Groww TOTP.',
}

const CHECK_JOB: Job = {
  name: 'upstox_token_check',
  description: 'Checks the Upstox token.',
  schedule: '0 7 * * *',
  timezone: 'Asia/Kolkata',
  trading_days_only: false,
  catch_up_seconds: 43200,
  next_run_at: '2026-11-21T07:00:00+05:30',
  last_run: null,
  last_succeeded_at: null,
  pending_run_id: null,
}

function serve(connection: Connection, onPost?: () => Response) {
  let pending: number | null = null
  const fetchMock = vi.fn(async (request: Request) => {
    const route = `${request.method} ${new URL(request.url).pathname}`
    if (route === 'GET /api/connections') return json({ connections: [connection, GROWW] })
    if (route === 'GET /api/jobs') return json([{ ...CHECK_JOB, pending_run_id: pending }])
    if (route === 'POST /api/jobs/upstox_token_check/runs' && onPost) {
      pending = 9
      return onPost()
    }
    throw new Error(`unexpected ${route}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderCard() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <ConnectionsCard />
    </QueryClientProvider>,
  )
}

async function block(name: string) {
  return within(await screen.findByRole('region', { name }))
}

const NEW_TOKEN = /Generate a new Analytics Token on the Upstox developer page, replace the token file on the server, then run the check\./

describe('Connections card', () => {
  it('shows a working token with its expiry, days left, last check and answer', async () => {
    serve(upstox({}))
    renderCard()
    const card = await block('Upstox')

    expect(card.getByText('Working').closest('[data-status]')).toHaveAttribute('data-status', 'ok')
    expect(card.getByText('3 Sep 2027')).toBeInTheDocument()
    expect(card.getByText('287 days')).toBeInTheDocument()
    expect(card.getByText('20 Nov 2026, 07:00 IST')).toBeInTheDocument()
    expect(card.getByText('HTTP 200')).toBeInTheDocument()
    expect(card.queryByText(NEW_TOKEN)).not.toBeInTheDocument()
    expect(screen.getByText(/Replace the token file on the server; see PROGRESS\./)).toBeInTheDocument()
  })

  const cases: [ConnectionState, Partial<Connection>, string, string, RegExp | null][] = [
    ['ok', {}, 'Working', 'ok', null],
    ['expiring', { days_left: 3, expires_at: '2026-11-23T03:30:00+05:30' }, 'Expiring soon', 'warning', NEW_TOKEN],
    ['expired', { days_left: -2, http_status: null, detail: 'It expired on 18 Nov 2026 03:30 IST.' }, 'Expired', 'error', NEW_TOKEN],
    ['rejected', { http_status: 401, detail: 'GET /v2/market/status/NSE was refused: UDAPI100050' }, 'Refused', 'error', /Upstox refused the token/],
    ['missing', { expires_at: null, days_left: null, http_status: null }, 'No token file', 'error', /UPSTOX_ANALYTICS_TOKEN_FILE/],
    ['unreadable', { expires_at: null, days_left: null, http_status: null }, 'Unreadable', 'error', /does not hold an Analytics Token/],
    ['unconfirmed', { http_status: 503 }, 'Not confirmed', 'warning', /did not say whether the token works/],
    ['never_checked', { checked_at: null, expires_at: null, days_left: null, http_status: null }, 'Never checked', 'stale', /Run the check/],
  ]

  it.each(cases)('shows the %s state in words, with its colour and what to do', async (state, overrides, label, status, todo) => {
    serve(upstox({ state, ...overrides }))
    renderCard()
    const card = await block('Upstox')

    expect(card.getByText(label).closest('[data-status]')).toHaveAttribute('data-status', status)
    if (todo) expect(card.getByText(todo)).toBeInTheDocument()
    if (overrides.detail) expect(card.getByText(overrides.detail)).toBeInTheDocument()
    expect(card.getByRole('button', { name: 'Run check now' })).toBeEnabled()
  })

  it('counts days past expiry and the expiry day itself', async () => {
    serve(upstox({ state: 'expired', days_left: -2, http_status: null }))
    renderCard()
    expect((await block('Upstox')).getByText('2 days ago')).toBeInTheDocument()
  })

  it('says no request was sent when the check stopped before Upstox', async () => {
    serve(upstox({ state: 'expired', days_left: 0, http_status: null }))
    renderCard()
    const card = await block('Upstox')
    expect(card.getByText('Expiry day')).toBeInTheDocument()
    expect(card.getByText('No request')).toBeInTheDocument()
  })

  it('shows Groww as not built with what it waits for', async () => {
    serve(upstox({}))
    renderCard()
    const card = await block('Groww')

    expect(card.getByText('Not built').closest('[data-status]')).toHaveAttribute('data-status', 'estimated')
    expect(card.getByText(/Waits for The Groww login test \(Phase 0 item 2\)/)).toBeInTheDocument()
    expect(card.queryByRole('button')).not.toBeInTheDocument()
  })

  it('runs the check now through the jobs route and shows the waiting request', async () => {
    const user = userEvent.setup()
    const fetchMock = serve(upstox({ state: 'expiring', days_left: 3 }), () =>
      json({ id: 9, job_name: 'upstox_token_check', trigger: 'manual', status: 'pending' }, 202),
    )
    renderCard()
    const card = await block('Upstox')
    await waitFor(() => expect(card.getByRole('button', { name: 'Run check now' })).toBeEnabled())

    await user.click(card.getByRole('button', { name: 'Run check now' }))

    expect(await card.findByRole('status')).toHaveTextContent('The check is waiting for the worker.')
    expect(card.getByRole('button', { name: 'Run check now' })).toBeDisabled()
    const posts = fetchMock.mock.calls.filter(([request]) => request.method === 'POST')
    expect(posts.map(([request]) => new URL(request.url).pathname)).toEqual(['/api/jobs/upstox_token_check/runs'])
  })
})
