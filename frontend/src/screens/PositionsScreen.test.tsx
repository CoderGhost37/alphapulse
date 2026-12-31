import { screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CLOSED_REFRESH_MS, LIVE_REFRESH_MS, refreshAfter, type Position, type Positions, type PositionTotals } from '../api/positions'
import { renderApp } from '../test/renderApp'

const SESSION = { opens_at: '2025-06-02T09:15:00+05:30', closes_at: '2025-06-02T15:30:00+05:30' }

function position(overrides: Partial<Position> = {}): Position {
  return {
    isin: 'INE00003A013',
    symbol: 'STOCK3',
    name: 'Stock 3 Limited',
    asset_class: 'equity',
    quantity: '10',
    reconciliation: 'reconciled',
    entry: {
      quantity: '10',
      average_price: '112.0000',
      invested: '1120.00',
      buys: [
        { on: '2024-01-15', quantity: '4', unit_cost: '100.00' },
        { on: '2024-11-01', quantity: '6', unit_cost: '120.00' },
      ],
    },
    entry_missing: null,
    price: { basis: 'live', price: '150.25', traded_at: '2025-06-02T10:01:00+05:30', day: '2025-06-02', previous: '149.00' },
    value: '1502.50',
    gain: '382.50',
    gain_pct: '34.15',
    day_change: '12.50',
    day_change_pct: '0.84',
    versus: [
      { index: 'Nifty 50', holding_pct: '30.00', index_pct: '2.50', excess_pct: '27.50', excess: '308.00', as_of: '2025-05-30', reason: null },
      { index: 'Nifty 500', holding_pct: null, index_pct: null, excess_pct: null, excess: null, as_of: null, reason: 'No Nifty 500 close is stored yet.' },
    ],
    stop: { line: '140.00', session: '2025-05-30', distance: '10.25', distance_pct: '6.82', to_line: '102.50', met: false, under_now: false },
    stop_missing: null,
    call: { verb: 'hold', rank: 12, trade_date: '2025-06-02', prices_session: '2025-05-30', later: null, why: null },
    call_missing: null,
    turning: [{ on: '2025-11-02', days: 153, quantity: '6' }],
    long_term: '4',
    terms_missing: null,
    tax: { tax: '61.00', short_gain: '181.50', long_gain: '201.00', refused: null, wait_until: null, wait_saves: null, note: null },
    ...overrides,
  }
}

function totals(overrides: Partial<PositionTotals> = {}): PositionTotals {
  return {
    value: '2702.50',
    unpriced: 0,
    invested: '1120.00',
    gain: '382.50',
    gain_pct: '34.15',
    without_entry: 1,
    day_change: '12.50',
    day_change_pct: '0.84',
    day_change_left_out: 1,
    versus: [],
    stops_met: 0,
    tax: { tax: '61.00', short_gain: null, long_gain: null, refused: null, wait_until: null, wait_saves: null, note: null },
    tax_unestimated: 1,
    ...overrides,
  }
}

const UNKNOWN = 'Groww shows 12 and the lots hold 10, so what it cost is not known until they agree.'

function read(overrides: Partial<Positions> = {}): Positions {
  return {
    now: '2025-06-02T10:02:00+05:30',
    market: { open: true, session: SESSION, next_session: SESSION, feed: 'live', redis_unreachable: false },
    groww_synced_at: '2025-06-02T08:52:00+05:30',
    today_waiting: null,
    calls_from: '2025-06-02',
    positions: [
      position(),
      position({
        isin: 'INE00004A014',
        symbol: 'STOCK4',
        quantity: '12',
        reconciliation: 'unreconciled',
        entry: null,
        entry_missing: UNKNOWN,
        price: { basis: 'close', price: '100.00', traded_at: null, day: '2025-05-30', previous: null },
        value: '1200.00',
        gain: null,
        gain_pct: null,
        day_change: null,
        day_change_pct: null,
        versus: [],
        turning: null,
        long_term: null,
        stop: { line: '110.00', session: '2025-05-30', distance: '-10.00', distance_pct: '-10.00', to_line: '-120.00', met: true, under_now: true },
        call: { verb: 'sell', rank: null, trade_date: '2025-06-02', prices_session: '2025-05-30', later: 'long_term', why: null },
        tax: { tax: null, short_gain: null, long_gain: null, refused: 'The holding is unreconciled.', wait_until: null, wait_saves: null, note: null },
      }),
    ],
    totals: totals(),
    ...overrides,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(body: Positions) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/positions') return json(body)
      return json({ detail: 'Not found' }, 404)
    }),
  )
}

describe('Positions', () => {
  it('shows each holding against its entry, the index, Today’s stop and call, and its tax', async () => {
    stubApi(read())
    renderApp('/portfolio/positions')

    const table = within(await screen.findByRole('table', { name: 'Each holding' }))
    const held = within(table.getByRole('row', { name: /STOCK3/ }))
    expect(held.getByText('Avg ₹112.00 · 10 shares')).toBeInTheDocument()
    expect(held.getByText('4 on 15 Jan 2024, 6 on 1 Nov 2024')).toBeInTheDocument()
    expect(held.getByText('Live · 10:01:00 IST')).toBeInTheDocument()
    expect(held.getByText('+₹382.50')).toBeInTheDocument()
    expect(held.getByText('+27.50 pp')).toBeInTheDocument()
    expect(held.getByText('Nifty 500: No Nifty 500 close is stored yet.')).toBeInTheDocument()
    expect(held.getByText('₹10.25 a share (6.82%) above the line at ₹140.00')).toBeInTheDocument()
    expect(held.getByText('Hold · rank 12')).toBeInTheDocument()
    expect(held.getByText('6 turn long-term in 153 days, on 2 Nov 2025')).toBeInTheDocument()
    expect(held.getByText('₹61.00 tax')).toBeInTheDocument()
    expect(screen.getByText('The market is open. Prices are live from the feed and refresh every 30 seconds.')).toBeInTheDocument()
  })

  it('withholds the cost it does not know and says when the stop is met', async () => {
    stubApi(read())
    renderApp('/portfolio/positions')

    const table = within(await screen.findByRole('table', { name: 'Each holding' }))
    const unknown = within(table.getByRole('row', { name: /STOCK4/ }))
    expect(unknown.getByText('Cost not known')).toBeInTheDocument()
    expect(unknown.getByText(UNKNOWN)).toBeInTheDocument()
    expect(unknown.getByText('Close of 30 May 2025')).toBeInTheDocument()
    expect(unknown.getByText('Stop met at the close of 30 May 2025: Today sells.')).toBeInTheDocument()
    expect(unknown.getByText('waits until its young shares are long-term')).toBeInTheDocument()
    expect(unknown.queryByText('₹0.00')).not.toBeInTheDocument()
    expect(screen.getByText('1 holding has no known cost and is left out of the gain.')).toBeInTheDocument()
    expect(screen.getByText('1 sale has no estimate and is left out.')).toBeInTheDocument()
  })

  it('says the market is closed on a holiday and when it opens next', async () => {
    const monday = { opens_at: '2025-06-09T09:15:00+05:30', closes_at: '2025-06-09T15:30:00+05:30' }
    stubApi(read({ market: { open: false, session: null, next_session: monday, feed: 'idle', redis_unreachable: false } }))
    renderApp('/portfolio/positions')

    expect(await screen.findByText('The market is closed today. Prices are the last close. The next session opens 9 Jun 2025, 09:15 IST.')).toBeInTheDocument()
  })
})

describe('refreshAfter', () => {
  it('reads live prices every 30 seconds only while the market is open', () => {
    expect(refreshAfter(read())).toBe(LIVE_REFRESH_MS)
    const closed = read({ market: { ...read().market, open: false } })
    expect(refreshAfter(closed)).toBe(CLOSED_REFRESH_MS)
    expect(refreshAfter(undefined)).toBe(CLOSED_REFRESH_MS)
  })
})
