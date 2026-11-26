import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { OVERVIEW } from '../api/overview'
import { useSetPlaced } from '../api/picks'
import { createQueryClient } from '../api/queryClient'
import { OverviewScreen } from './OverviewScreen'

const STEP = { isin: 'INE040A01034', name: 'HDFC Bank', symbol: 'HDFCBANK', action: 'trim', shares: '14', amount: '14000.00', part_done: false, check: false }
const READING = {
  as_of: '2026-11-26',
  next_steps: { reason: null, month: '2026-10-01', has_plan: true, waiting: null, steps: [STEP], left: 1, total: 1 },
  index: {
    reason: 'No trade is in the ledger yet.',
    fix: null,
    value: null,
    value_as_of: null,
    put_in: null,
    taken_out: null,
    gain: null,
    twin_value: null,
    twin_paid_out: null,
    twin_short: null,
    twin_short_since: null,
    twin_gain: null,
    ahead: null,
    twin_as_of: null,
    stale_prices: [],
    points: [],
    left_out: null,
  },
  allowance: {
    reason: 'No rule.',
    financial_year: 2026,
    allowance: null,
    used: null,
    left: null,
    above: null,
    profile_note: null,
    missing_sales: 0,
    soon: [],
    soon_reason: null,
    soon_unknown: 0,
    unvouched: [],
  },
  where: { reason: 'Failed.', slices: [], unpriced: [], unvouched: [] },
  sectors: { reason: 'Failed.', bars: [], unvouched: [], unpriced: 0 },
  largest: { reason: 'Failed.', holdings: [], unvouched: [], unpriced: 0 },
  fund_picks: { reason: 'Failed.' },
  trend_calm: { reason: 'Failed.', chart: [] },
  freshness: { reason: 'Failed.' },
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/** The first read answers at once; each later read waits for `later` or never answers. */
function stub(later: () => Promise<Response>) {
  let reads = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/overview') return reads++ === 0 ? json(READING) : later()
      if (url.pathname.endsWith('/placed')) return json({ status: 'ready', actions: [] })
      return json({})
    }),
  )
}

function Tick() {
  const placed = useSetPlaced()
  return (
    <button type="button" onClick={() => placed.mutate({ planId: 1, isin: STEP.isin, placed: true })}>
      Tick
    </button>
  )
}

/** Overview, or in its place a stand-in for Today with its tick, as moving between pages does. */
function Pages() {
  const [onToday, setOnToday] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOnToday((today) => !today)}>
        {onToday ? 'Back to Overview' : 'Go to Today'}
      </button>
      {onToday ? <Tick /> : <OverviewScreen />}
    </>
  )
}

function renderWith(client: QueryClient) {
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Pages />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const never = () => new Promise<Response>(() => {})

describe('the Overview’s next steps', () => {
  it('show no step after a saved tick while the next read is still on its way', async () => {
    stub(never)
    renderWith(createQueryClient())
    expect(await screen.findByText('Sell 14 shares', {}, { timeout: 10_000 })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Go to Today' }))
    await userEvent.click(screen.getByRole('button', { name: 'Tick' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.objectContaining({ method: 'PUT' })))
    await userEvent.click(screen.getByRole('button', { name: 'Back to Overview' }))

    expect(await screen.findByText('Loading the overview.')).toBeInTheDocument()
    expect(screen.queryByText('Sell 14 shares')).not.toBeInTheDocument()
  })

  it('show no step while an earlier read is being refreshed', async () => {
    stub(never)
    const client = createQueryClient()
    renderWith(client)
    await screen.findByText('Sell 14 shares', {}, { timeout: 10_000 })

    void client.invalidateQueries({ queryKey: OVERVIEW })

    expect(await screen.findByText(/^Refreshing the steps/)).toBeInTheDocument()
    expect(screen.queryByText('Sell 14 shares')).not.toBeInTheDocument()
  })

  it('show no step when the refresh fails', async () => {
    stub(async () => json({ detail: 'boom' }, 500))
    const client = createQueryClient()
    renderWith(client)
    await screen.findByText('Sell 14 shares', {}, { timeout: 10_000 })

    void client.invalidateQueries({ queryKey: OVERVIEW })

    expect(await screen.findByText('The steps could not be refreshed. Today shows the current plan.', {}, { timeout: 10_000 })).toBeInTheDocument()
    expect(screen.queryByText('Sell 14 shares')).not.toBeInTheDocument()
  })
})
