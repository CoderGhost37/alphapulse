import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Indicator, Prices, Watchable, Watchlist, WatchlistRow } from '../api/watchlist'
import { FakeEventSource, feed } from '../test/eventSource'
import { renderApp } from '../test/renderApp'

const DAY = '2026-11-18'

function indicator(name: string, value: string | null, relative: string | null, reason: string | null = null): Indicator {
  return {
    value,
    relative,
    reason,
    working:
      value === null
        ? null
        : {
            indicator: name,
            formula: `${name} formula in words.`,
            parameters: { period: 14 },
            sessions: 6684,
            first_day: '2000-01-03',
            seed: { first_day: '2000-01-03', last_day: '2000-01-21', description: 'simple average of the first values' },
            first_value_day: '2000-01-21',
            steps: [
              { day: '2026-11-17', outputs: { value: '70.1' }, inputs: { close: '1367.00000000', period: '14' } },
              { day: DAY, outputs: { value: value }, inputs: { close: '1363.00000000', period: '14' } },
            ],
          },
  }
}

function change(percent: string | null, base: string | null, reason: string | null = null) {
  return { percent, wanted: base ?? '2026-08-18', base_day: base, base_close: base ? '1300.00' : null, reason }
}

function prices(close: string, month: string, overrides: Partial<Prices> = {}): Prices {
  return {
    close,
    day: DAY,
    first_day: '2000-01-03',
    sessions: 6684,
    stale: null,
    change_1d: change('-0.29', '2026-11-17'),
    change_1m: change(month, '2026-10-16'),
    change_3m: change('3.10', '2026-08-18'),
    range_52w: {
      since: '2025-11-18',
      sessions: 248,
      partial: false,
      high: '1611.80',
      high_day: '2026-01-05',
      low: '1152.20',
      low_day: '2026-10-13',
      from_high: '-15.4362',
      from_low: '18.2954',
    },
    rsi_14: indicator('RSI(14)', '73.402', null),
    atr_14: indicator('ATR(14)', '27.5589', '2.0219'),
    ema_50: indicator('EMA(50)', '1290.5', '5.62'),
    ema_200: indicator('EMA(200)', '1313.2605', '3.7875'),
    ...overrides,
  }
}

function row(symbol: string, overrides: Partial<WatchlistRow> = {}): WatchlistRow {
  return {
    isin: `INE${symbol}01`,
    symbol,
    name: `${symbol} Ltd`,
    asset_class: 'equity',
    sector_code: 'energy',
    sector_name: 'Energy',
    book: 'long_term',
    origin: 'manual',
    added_at: '2026-11-20T21:00:00+05:30',
    note: null,
    candidate_state: null,
    prices: prices('1363.00000000', '12.53'),
    missing: null,
    ...overrides,
  }
}

const ROWS: WatchlistRow[] = [
  row('RELIANCE', { origin: 'candidate', candidate_state: 'watchlist' }),
  row('ABB', { prices: prices('5200.00000000', '-4.10'), note: 'Capex cycle' }),
  row('NEWCO', {
    book: 'short_term',
    prices: prices('210.00000000', '1.00', {
      ema_200: indicator('EMA(200)', null, null, 'EMA(200) needs 200 sessions; 150 are stored.'),
      change_3m: change(null, null, 'No close is stored on 18 Aug 2026 or in the 7 days before it.'),
    }),
  }),
  row('NOBARS', {
    book: 'short_term',
    prices: null,
    missing: 'Bars arrive with the next daily bars run.',
  }),
]

const WATCHABLE: Watchable[] = [
  { isin: 'INEINFY01', symbol: 'INFY', name: 'Infosys Ltd', asset_class: 'equity', sector_name: 'IT', watched: false, has_bars: true },
  { isin: 'INEABB01', symbol: 'ABB', name: 'ABB Ltd', asset_class: 'equity', sector_name: 'Capital goods', watched: true, has_bars: true },
  { isin: 'INF204KB17I5', symbol: 'GOLDBEES', name: 'NIP IND ETF GOLD BEES', asset_class: 'gold', sector_name: null, watched: false, has_bars: false },
]

function watchlist(rows: WatchlistRow[]): Watchlist {
  return {
    as_of: '2026-11-20',
    cap: 50,
    watched: rows.length,
    books: (['long_term', 'short_term'] as const).map((book) => ({ book, rows: rows.filter((r) => r.book === book) })),
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(refuseAdd?: string) {
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/watchlist') return json(watchlist(ROWS))
      if (key === 'GET /api/watchlist/instruments') return json(WATCHABLE)
      const body = request.method === 'DELETE' ? null : await request.json()
      writes.push({ key, body })
      if (refuseAdd && key === 'POST /api/watchlist') return json({ detail: refuseAdd }, 409)
      return json({})
    }),
  )
  return { writes }
}

function book(name: RegExp) {
  return within(screen.getByRole('table', { name }))
}

describe('Watchlist', () => {
  it('shows each book with its rows, their research links and the stops to come', async () => {
    stubApi()
    renderApp('/watchlist')

    expect(await screen.findByRole('heading', { name: 'Long-term book (2)' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Short-term book (2)' })).toBeInTheDocument()
    const long = book(/Long-term book/)
    expect(long.getAllByRole('row')).toHaveLength(3)
    expect(long.getByRole('link', { name: 'RELIANCE Ltd' })).toHaveAttribute('href', '/dossier/INERELIANCE01')
    const reliance = within(long.getByRole('row', { name: /RELIANCE Ltd/ }))
    expect(reliance.getByText(/From the board \(Watchlist\)/)).toBeInTheDocument()
    expect(reliance.getByRole('link', { name: 'Thesis' })).toHaveAttribute('href', '/candidates?isin=INERELIANCE01')
    expect(reliance.getByRole('link', { name: 'Move on the board' })).toBeInTheDocument()
    expect(reliance.getByText('₹1,363.00')).toBeInTheDocument()
    expect(reliance.getByText('+12.53%')).toBeInTheDocument()
    expect(reliance.getByText('−15.44%')).toBeInTheDocument()
    expect(reliance.getByText('73.40')).toBeInTheDocument()
    expect(reliance.getByText('2.02%')).toBeInTheDocument()
    expect(reliance.getByText('+3.79%')).toBeInTheDocument()
    expect(screen.getByText('Item 28')).toBeInTheDocument()
  })

  it('shows a live price and its 1-day change in the Close and 1 day cells, and the stored close elsewhere', async () => {
    stubApi()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Long-term book (2)' })
    const reliance = () => within(book(/Long-term book/).getByRole('row', { name: /RELIANCE Ltd/ }))
    const abb = () => within(book(/Long-term book/).getByRole('row', { name: /ABB Ltd/ }))

    const quote = { price: '1380.50', previous_close: '1363.00', traded_at: '2026-11-23T10:00:00+05:30', quantity: 5, circuit: null }
    act(() =>
      FakeEventSource.latest().send({
        type: 'snapshot',
        book_visible: true,
        quotes: { 'isin:INERELIANCE01': quote, 'isin:INEABB01': { ...quote, price: '5100.00', traded_at: '2026-11-18T15:29:58+05:30' } },
        feed: feed('live'),
      }),
    )

    expect(reliance().getByText('₹1,380.50')).toBeInTheDocument()
    expect(reliance().getByText('Live · 10:00:00 IST')).toBeInTheDocument()
    expect(reliance().getByText('+1.28%')).toBeInTheDocument()
    expect(reliance().getByText('+12.53%')).toBeInTheDocument()
    expect(abb().getByText('₹5,200.00')).toBeInTheDocument()
    expect(abb().getByText('18 Nov 2026')).toBeInTheDocument()
    expect(abb().getByText('−0.29%')).toBeInTheDocument()
  })

  it('marks a gold ETF and links only shares to the Dossier', async () => {
    const gold = row('GOLDBEES', {
      isin: 'INF204KB17I5',
      name: 'NIP IND ETF GOLD BEES',
      asset_class: 'gold',
      sector_code: null,
      sector_name: null,
    })
    vi.stubGlobal('fetch', vi.fn(async () => json(watchlist([row('RELIANCE'), gold]))))
    renderApp('/watchlist')

    await screen.findByRole('heading', { name: 'Long-term book (2)' })
    const long = book(/Long-term book/)
    const etf = within(long.getByRole('row', { name: /NIP IND ETF GOLD BEES/ }))
    expect(etf.getByText('GOLDBEES · Gold ETF')).toBeInTheDocument()
    expect(etf.queryByRole('link', { name: 'NIP IND ETF GOLD BEES' })).not.toBeInTheDocument()
    expect(long.getByRole('link', { name: 'RELIANCE Ltd' })).toHaveAttribute('href', '/dossier/INERELIANCE01')
  })

  it('says why a value is missing instead of showing zero', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')

    const reasons = within(await screen.findByRole('region', { name: 'Missing values in the short-term book' }))
    expect(reasons.getByText(/EMA\(200\) needs 200 sessions; 150 are stored\./)).toBeInTheDocument()
    expect(reasons.getByText(/No close is stored on 18 Aug 2026/)).toBeInTheDocument()
    expect(reasons.getByText(/Bars arrive with the next daily bars run\./)).toBeInTheDocument()
    expect(within(book(/Short-term book/).getByRole('row', { name: /NOBARS/ })).getByText('No bars')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Close vs EMA(200) for NEWCO: no value, why' }))
    const drawer = await screen.findByRole('dialog', { name: 'How was this calculated' })
    expect(within(drawer).getAllByText('No value').length).toBeGreaterThan(0)
    expect(within(drawer).getAllByText('EMA(200) needs 200 sessions; 150 are stored.').length).toBeGreaterThan(0)
  })

  it('sorts both books by a column, missing values last', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Long-term book (2)' })

    const names = (name: RegExp) =>
      book(name)
        .getAllByRole('row')
        .slice(1)
        .map((r) => within(r).getAllByRole('link')[0]!.textContent)
    expect(names(/Long-term book/)).toEqual(['ABB Ltd', 'RELIANCE Ltd'])

    const header = (name: RegExp, column: string) => book(name).getByRole('columnheader', { name: column })
    await user.click(within(header(/Long-term book/, '1 month')).getByRole('button'))
    expect(names(/Long-term book/)).toEqual(['RELIANCE Ltd', 'ABB Ltd'])
    expect(header(/Long-term book/, '1 month')).toHaveAttribute('aria-sort', 'descending')
    expect(header(/Short-term book/, '1 month')).toHaveAttribute('aria-sort', 'descending')

    await user.click(within(header(/Short-term book/, 'Close')).getByRole('button'))
    expect(names(/Short-term book/)).toEqual(['NEWCO Ltd', 'NOBARS Ltd'])
    await user.click(within(header(/Short-term book/, 'Close')).getByRole('button'))
    expect(header(/Short-term book/, 'Close')).toHaveAttribute('aria-sort', 'ascending')
    expect(names(/Short-term book/)).toEqual(['NEWCO Ltd', 'NOBARS Ltd'])
    expect(names(/Long-term book/)).toEqual(['RELIANCE Ltd', 'ABB Ltd'])
  })

  it('opens the working of an indicator in the calculation drawer', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Long-term book (2)' })

    await user.click(screen.getByRole('button', { name: 'Close vs EMA(200) for RELIANCE, how was this calculated' }))

    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('EMA(200) formula in words.')).toBeInTheDocument()
    expect(drawer.getByText('₹1,313.26, close +3.79%')).toBeInTheDocument()
    expect(drawer.getByText('6684 sessions from 3 Jan 2000')).toBeInTheDocument()
    expect(drawer.getByText('18 Nov 2026')).toBeInTheDocument()
    expect(drawer.getByText('close 1,363.0000 · period 14')).toBeInTheDocument()
    expect(drawer.getByText('(₹1,363.00 − ₹1,313.26) ÷ ₹1,313.26 × 100')).toBeInTheDocument()

    await user.click(drawer.getByRole('button', { name: /close/i }))
    await user.click(screen.getByRole('button', { name: 'Change over 1 month for ABB, how was this calculated' }))
    const change = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(change.getByText('Close on 16 Oct 2026')).toBeInTheDocument()
    expect(change.getByText('(₹5,200.00 − ₹1,300.00) ÷ ₹1,300.00 × 100')).toBeInTheDocument()
  })

  it('adds a name found by search into the book chosen', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Add a name' })

    await user.type(screen.getByRole('searchbox', { name: 'Symbol or name' }), 'l')
    const matches = within(screen.getByRole('list', { name: 'Matching instruments' }))
    expect(matches.getByRole('button', { name: /ABB Ltd/ })).toBeDisabled()
    await user.click(matches.getByRole('button', { name: /Infosys Ltd/ }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Book' }), 'short_term')
    await user.type(screen.getByRole('textbox', { name: /Note/ }), 'Results on 12 Jan')
    await user.click(screen.getByRole('button', { name: 'Add to watchlist' }))

    await waitFor(() =>
      expect(writes).toEqual([
        { key: 'POST /api/watchlist', body: { isin: 'INEINFY01', book: 'short_term', note: 'Results on 12 Jan' } },
      ]),
    )
    expect(await screen.findByText('INFY is on the watchlist.')).toBeInTheDocument()
  })

  it('adds a tracked ETF with no bars yet and says when they arrive', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Add a name' })

    await user.type(screen.getByRole('searchbox', { name: 'Symbol or name' }), 'gold')
    const match = within(screen.getByRole('list', { name: 'Matching instruments' })).getByRole('button', {
      name: /NIP IND ETF GOLD BEES/,
    })
    expect(match).toHaveTextContent('GOLDBEES · Gold ETF · No bars yet')
    await user.click(match)
    await user.click(screen.getByRole('button', { name: 'Add to watchlist' }))

    await waitFor(() =>
      expect(writes).toEqual([{ key: 'POST /api/watchlist', body: { isin: 'INF204KB17I5', book: 'long_term', note: '' } }]),
    )
    expect(
      await screen.findByText('GOLDBEES is on the watchlist. Bars arrive with the next daily bars run.'),
    ).toBeInTheDocument()
  })

  it('shows why an add was refused', async () => {
    stubApi("The watchlist holds 50 names, the plan's cap.")
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Add a name' })

    await user.type(screen.getByRole('searchbox', { name: 'Symbol or name' }), 'infy')
    await user.click(screen.getByRole('button', { name: /Infosys Ltd/ }))
    await user.click(screen.getByRole('button', { name: 'Add to watchlist' }))

    expect(await screen.findByRole('alert')).toHaveTextContent("The watchlist holds 50 names, the plan's cap.")
  })

  it('changes a book and a note in place, and removes a name added by hand', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/watchlist')
    await screen.findByRole('heading', { name: 'Long-term book (2)' })

    await user.selectOptions(screen.getByRole('combobox', { name: 'Book for ABB' }), 'short_term')
    await user.click(screen.getByRole('button', { name: 'Edit the note on ABB' }))
    const note = screen.getByRole('textbox', { name: 'Note on ABB' })
    expect(note).toHaveValue('Capex cycle')
    await user.clear(note)
    await user.type(note, 'Order book')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await user.click(screen.getByRole('button', { name: 'Remove ABB' }))

    await waitFor(() =>
      expect(writes).toEqual([
        { key: 'PATCH /api/watchlist/INEABB01', body: { book: 'short_term' } },
        { key: 'PATCH /api/watchlist/INEABB01', body: { note: 'Order book' } },
        { key: 'DELETE /api/watchlist/INEABB01', body: null },
      ]),
    )
    expect(screen.queryByRole('button', { name: 'Remove RELIANCE' })).not.toBeInTheDocument()
  })
})
