import { onlineManager } from '@tanstack/react-query'
import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CLOSED_REFRESH_MS, LIVE_REFRESH_MS, POSITIONS, refreshAfter, type Position, type Positions, type PositionTotals } from '../api/positions'
import { renderApp } from '../test/renderApp'

const OPENS = '2025-06-02T09:15:00+05:30'

function position(overrides: Partial<Position> = {}): Position {
  return {
    isin: 'INE00003A013',
    symbol: 'STOCK3',
    name: 'Stock 3 Limited',
    quantity: '10',
    reconciliation: 'reconciled',
    entry: {
      quantity: '10',
      average_price: '112.0000',
      buys: [
        { on: '2024-01-15', quantity: '4' },
        { on: '2024-11-01', quantity: '6' },
      ],
    },
    entry_missing: null,
    price: { basis: 'live', price: '150.25', traded_at: '2025-06-02T10:01:00+05:30', day: '2025-06-02' },
    quote_left_out: null,
    value: '1502.50',
    unsettled: null,
    gain: '382.50',
    gain_pct: '34.15',
    gain_missing: null,
    day_change: '12.50',
    day_change_pct: '0.84',
    versus: [
      { index: 'Nifty 50', excess_pct: '27.50', as_of: '2025-05-30', reason: null },
      { index: 'Nifty 500', excess_pct: null, as_of: null, reason: 'No Nifty 500 close is stored yet.' },
    ],
    stop: { line: '140.00', session: '2025-05-30', distance: '10.25', distance_pct: '6.82', met: false, under_now: false },
    stop_missing: null,
    call: { verb: 'hold', rank: 12, state: null, later: null, why: null },
    call_missing: null,
    turning: [
      { on: '2025-11-02', days: 153, quantity: '6' },
      { on: '2026-01-10', days: 222, quantity: '3' },
    ],
    turning_missing: null,
    tax: { tax: '61.00', refused: null },
    ...overrides,
  }
}

function totals(overrides: Partial<PositionTotals> = {}): PositionTotals {
  return {
    value: '2702.50',
    value_left_out: 0,
    invested: '1120.00',
    gain: '382.50',
    gain_pct: '34.15',
    gain_left_out: 1,
    day_change: '12.50',
    day_change_pct: '0.84',
    day_change_of: '2025-06-02',
    day_change_left_out: 1,
    versus: [],
    versus_left_out: 1,
    stops_met: 0,
    stops_left_out: 0,
    tax: { tax: '61.00', refused: null },
    tax_left_out: 1,
    ...overrides,
  }
}

const UNKNOWN = 'Groww shows 12 and the lots hold 10, so what it cost is not known until they agree.'

function read(overrides: Partial<Positions> = {}): Positions {
  return {
    market: { open: true, trading_day: true, next_opens_at: OPENS, feed: 'live', redis_unreachable: false },
    groww_synced_at: '2025-06-02T08:52:00+05:30',
    incomplete_sync: false,
    today_waiting: null,
    calls_from: '2025-06-02',
    tax_note: null,
    positions: [
      position(),
      position({
        isin: 'INE00004A014',
        symbol: 'STOCK4',
        quantity: '12',
        reconciliation: 'unreconciled',
        entry: null,
        entry_missing: UNKNOWN,
        price: { basis: 'close', price: '100.00', traded_at: null, day: '2025-05-30' },
        value: '1200.00',
        gain: null,
        gain_pct: null,
        day_change: null,
        day_change_pct: null,
        versus: [],
        turning: null,
        stop: { line: '110.00', session: '2025-05-30', distance: '-10.00', distance_pct: '-10.00', met: true, under_now: true },
        call: { verb: 'sell', rank: null, state: null, later: 'long_term', why: null },
        tax: { tax: null, refused: 'The holding is unreconciled.' },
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
    expect(held.getByText('At the close of 30 May 2025')).toBeInTheDocument()
    expect(held.getByText('No Nifty 500 close is stored yet.')).toBeInTheDocument()
    expect(held.getByText('₹10.25 a share (6.82%) above the line at ₹140.00')).toBeInTheDocument()
    expect(held.getByText('Hold · rank 12')).toBeInTheDocument()
    expect(held.getByText('6 turn long-term in 153 days, on 2 Nov 2025; 3 on 10 Jan 2026')).toBeInTheDocument()
    expect(held.getByText('₹61.00')).toBeInTheDocument()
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
    expect(unknown.getByText('Stop met at the close of 30 May 2025.')).toBeInTheDocument()
    expect(unknown.getByText('The sale waits until its young shares are long-term.')).toBeInTheDocument()
    // Its value is not under Gain.
    const cells = unknown.getAllByRole('cell')
    expect(cells[3]).toHaveTextContent('₹1,200.00')
    expect(cells[4]).toHaveTextContent('Not known')
    expect(unknown.queryByText('₹0.00')).not.toBeInTheDocument()
    // The gain, what was invested and the tax, each over the one holding it knows.
    expect(screen.getAllByText('1 of 2 holdings left out: not known.')).toHaveLength(3)
    expect(screen.getByText('Of 2 Jun 2025. 1 of 2 holdings left out: not known.')).toBeInTheDocument()
  })

  it('says why a newer trade is not the price and why there is no gain', async () => {
    const left = 'The feed’s last trade is too old.'
    const waits = 'It waits for a price from the day its newest shares came.'
    stubApi(read({ positions: [position({ quote_left_out: left, gain: null, gain_pct: null, gain_missing: waits })] }))
    renderApp('/portfolio/positions')

    const row = within(await screen.findByRole('row', { name: /STOCK3/ }))
    expect(row.getByText(left)).toBeInTheDocument()
    expect(row.getByText(waits)).toBeInTheDocument()
  })

  it('says the market is closed on a holiday and when it opens next', async () => {
    stubApi(read({ market: { open: false, trading_day: false, next_opens_at: '2025-06-09T09:15:00+05:30', feed: 'idle', redis_unreachable: false } }))
    renderApp('/portfolio/positions')

    expect(await screen.findByText('The market is closed today. Each price is its last trade or its last close. The next session opens 9 Jun 2025, 09:15 IST.')).toBeInTheDocument()
  })

  it('shows a split’s price with no value, and unknown totals as unknown', async () => {
    const reason = 'A split is waiting to be confirmed.'
    const split = position({ entry: null, entry_missing: reason, unsettled: reason, value: null, gain: null, gain_pct: null, day_change: null, day_change_pct: null, versus: [], turning: null, stop: null, stop_missing: null, tax: { tax: null, refused: reason } })
    stubApi(read({ positions: [split], totals: totals({ value: null, value_left_out: 1, invested: null, gain: null, gain_pct: null, day_change: null, day_change_pct: null, day_change_of: null, tax: { tax: null, refused: null } }) }))
    renderApp('/portfolio/positions')

    const row = within(await screen.findByRole('row', { name: /STOCK3/ }))
    expect(row.getByText('No value')).toBeInTheDocument()
    expect(row.getAllByText(reason)).toHaveLength(1)
    expect(screen.queryByText('₹0.00')).not.toBeInTheDocument()
  })

  it('keeps the holdings when a later read fails, as an old reading with nothing live, and can ask again', async () => {
    stubApi(read())
    const { queryClient } = renderApp('/portfolio/positions')
    await screen.findByRole('table', { name: 'Each holding' })

    vi.stubGlobal('fetch', vi.fn(async () => json({ detail: 'down' }, 500)))
    void queryClient.refetchQueries({ queryKey: POSITIONS })
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Each holding' })).toBeInTheDocument()
    expect(screen.getByText(/^These figures were read .* and could not be refreshed since\. “Now” and “today” below mean then\.$/)).toBeInTheDocument()
    expect(screen.getByText('The calls and stop lines are of 2 Jun 2025.')).toBeInTheDocument()
    expect(screen.getByText('Last trade 2 Jun 2025, 10:01:00 IST')).toBeInTheDocument()
    expect(screen.queryByText(/The market is open|^Live ·/)).not.toBeInTheDocument()
  })

  it('shows an old reading as old while the browser is offline', async () => {
    stubApi(read())
    const { queryClient } = renderApp('/portfolio/positions')
    await screen.findByText('Live · 10:01:00 IST')

    onlineManager.setOnline(false)
    try {
      void queryClient.refetchQueries({ queryKey: POSITIONS })
      expect(await screen.findByText(/could not be refreshed since/)).toBeInTheDocument()
      expect(screen.queryByText(/The market is open|^Live ·/)).not.toBeInTheDocument()
    } finally {
      onlineManager.setOnline(true)
    }
  })
})

describe('Positions that are not the whole book', () => {
  it('hides every holding once the portfolio locks, and a later failure brings none back', async () => {
    stubApi(read())
    const { queryClient } = renderApp('/portfolio/positions')
    await screen.findByRole('table', { name: 'Each holding' })

    const refused = (status: number) =>
      vi.fn(async (request: Request) => (new URL(request.url).pathname === '/api/positions' ? json({ detail: 'refused' }, status) : json({ detail: 'Not found' }, 404)))
    vi.stubGlobal('fetch', refused(423))
    await queryClient.refetchQueries({ queryKey: POSITIONS })
    await waitFor(() => expect(screen.queryByRole('table', { name: 'Each holding' })).not.toBeInTheDocument())

    vi.stubGlobal('fetch', refused(500))
    await queryClient.refetchQueries()
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText('STOCK3')).not.toBeInTheDocument()
  })

  it('says when Groww’s sync left a holding unsaved and when no stop line was read', async () => {
    stubApi(read({ incomplete_sync: true, totals: totals({ stops_met: null, stops_left_out: 2 }) }))
    renderApp('/portfolio/positions')
    expect(await screen.findByText('Groww’s latest sync left a holding unsaved, so it is not your whole book.')).toBeInTheDocument()
    expect(screen.getByText('2 of 2 holdings have no stop line.')).toBeInTheDocument()
  })
})

describe('Positions once the unlock ends', () => {
  const unlocked = (until: number) => ({ password_set: true, authenticated: true, portfolio_lock_set: true, portfolio_unlocked: true, unlocked_until: new Date(until).toISOString() })

  function stubUnlocked(until: number) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        if (path === '/api/positions') return json(read())
        if (path === '/api/auth/state') return json(unlocked(until))
        return json({ detail: 'Not found' }, 404)
      }),
    )
  }

  it('hides and forgets every holding at the deadline while the browser is offline', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    stubUnlocked(Date.now() + 60_000)
    const { queryClient } = renderApp('/portfolio/positions', { readAuth: true })
    await screen.findByRole('table', { name: 'Each holding' })

    onlineManager.setOnline(false)
    try {
      await act(() => vi.advanceTimersByTimeAsync(50_000))
      expect(screen.getByText('STOCK3')).toBeInTheDocument()
      await act(() => vi.advanceTimersByTimeAsync(11_000))
      expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
      expect(screen.queryByText('STOCK3')).not.toBeInTheDocument()
      expect(queryClient.getQueryData(POSITIONS)).toBeUndefined()
    } finally {
      onlineManager.setOnline(true)
    }
  })

  it('shows and asks for no holding while the lock could not be read, and opens once it is', async () => {
    let authAnswers = false
    const asked: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        asked.push(path)
        if (path === '/api/positions') return json(read())
        if (path === '/api/auth/state') return authAnswers ? json(unlocked(Date.now() + 60_000)) : json({ detail: 'down' }, 500)
        return json({ detail: 'Not found' }, 404)
      }),
    )
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
    const { queryClient } = renderApp('/portfolio/positions', { readAuth: true })
    expect(await screen.findByText('Whether the portfolio is locked could not be read, so it is not shown.')).toBeInTheDocument()
    expect(asked).not.toContain('/api/positions')
    expect(queryClient.getQueryData(POSITIONS)).toBeUndefined()

    authAnswers = true
    act(() => screen.getByRole('button', { name: 'Try again' }).click())
    expect(await screen.findByText('STOCK3')).toBeInTheDocument()

    // The reading that opened it brought its deadline, which holds offline.
    onlineManager.setOnline(false)
    try {
      await act(() => vi.advanceTimersByTimeAsync(61_000))
      expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
      expect(screen.queryByText('STOCK3')).not.toBeInTheDocument()
      expect(queryClient.getQueryData(POSITIONS)).toBeUndefined()
    } finally {
      onlineManager.setOnline(true)
    }
  })

  it('locks every screen when the api refuses one read, though the login state then fails', async () => {
    stubUnlocked(Date.now() + 3_600_000)
    const { queryClient } = renderApp('/portfolio/positions', { readAuth: true })
    await screen.findByRole('table', { name: 'Each holding' })
    queryClient.setQueryData(['holdings'], { read: 'while unlocked' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => (new URL(request.url).pathname === '/api/positions' ? json({ detail: 'locked' }, 423) : json({ detail: 'down' }, 500))),
    )
    await act(() => queryClient.refetchQueries({ queryKey: POSITIONS }))
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText('STOCK3')).not.toBeInTheDocument()
    expect(queryClient.getQueryData(['holdings'])).toBeUndefined()
    // A refused read of the positions keeps nothing of the last one.
    expect(queryClient.getQueryData(POSITIONS) ?? null).toBeNull()
  })

  it('treats an unlock with no deadline as locked', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname
        if (path === '/api/positions') return json(read())
        if (path === '/api/auth/state') return json({ ...unlocked(Date.now()), unlocked_until: null })
        return json({ detail: 'Not found' }, 404)
      }),
    )
    renderApp('/portfolio/positions', { readAuth: true })
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
  })

  it('hides every holding as soon as another tab locks the portfolio, even offline', async () => {
    stubUnlocked(Date.now() + 3_600_000)
    const { queryClient } = renderApp('/portfolio/positions', { readAuth: true })
    await screen.findByRole('table', { name: 'Each holding' })

    onlineManager.setOnline(false)
    try {
      act(() => void window.dispatchEvent(new StorageEvent('storage', { key: 'alphapulse.portfolioLockedAt', newValue: '1' })))
      expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
      expect(queryClient.getQueryData(POSITIONS)).toBeUndefined()
    } finally {
      onlineManager.setOnline(true)
    }
  })

  it('leaves for the login screen when another tab logs out, offline and with no portfolio lock', async () => {
    stubApi(read())
    const { queryClient, router } = renderApp('/portfolio/positions')
    await screen.findByRole('table', { name: 'Each holding' })

    onlineManager.setOnline(false)
    try {
      act(() => void window.dispatchEvent(new StorageEvent('storage', { key: 'alphapulse.portfolioLockedAt', newValue: 'logout 1' })))
      await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
      expect(screen.queryByText('STOCK3')).not.toBeInTheDocument()
      expect(queryClient.getQueryData(POSITIONS)).toBeUndefined()
    } finally {
      onlineManager.setOnline(true)
    }
  })
})

describe('refreshAfter', () => {
  it('reads live prices every 30 seconds only while the market is open', () => {
    expect(refreshAfter(read())).toBe(LIVE_REFRESH_MS)
    const closed = read({ market: { ...read().market, open: false } })
    const opens = Date.parse(OPENS)
    expect(refreshAfter(closed, opens - 3_600_000)).toBe(CLOSED_REFRESH_MS)
    expect(refreshAfter(closed, opens - 60_000)).toBe(60_000)
    expect(refreshAfter(closed, opens + 60_000)).toBe(5_000)
    expect(refreshAfter(undefined)).toBe(CLOSED_REFRESH_MS)
  })
})
