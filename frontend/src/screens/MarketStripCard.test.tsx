import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { LiveEvent } from '../api/live'
import type { FlowDay, MarketFlows, MarketStrip, StripIndex } from '../api/market'
import { FakeEventSource, feed } from '../test/eventSource'
import { renderApp } from '../test/renderApp'

function change(percent: string | null, baseDay: string | null, reason: string | null = null) {
  return { percent, wanted: baseDay ?? '2025-11-20', base_day: baseDay, base_close: null, reason }
}

function index(code: string, name: string, overrides: Partial<StripIndex> = {}): StripIndex {
  return {
    code,
    name,
    source: 'upstox',
    instrument_key: `NSE_INDEX|${name}`,
    day: '2026-11-20',
    close: '26068.15000000',
    sessions: 251,
    stale: null,
    artifact_id: 7,
    change_1d: change('0.4512', '2026-11-19'),
    change_1m: change('-1.2034', '2026-10-20'),
    change_1y: change('10.5000', '2025-11-20'),
    range_1y: null,
    range_position: null,
    missing: null,
    ...overrides,
  }
}

const MISSING_BANK = index('NIFTY BANK', 'Nifty Bank', {
  day: null,
  close: null,
  sessions: 0,
  artifact_id: null,
  change_1d: null,
  change_1m: null,
  change_1y: null,
  missing: 'No daily bars are stored yet. The daily_bars job fetches them after the close.',
})

const STRIP: MarketStrip = {
  as_of: '2026-11-21T09:00:00+05:30',
  indices: [
    index('NIFTY 50', 'Nifty 50'),
    index('SENSEX', 'BSE Sensex', {
      instrument_key: 'BSE_INDEX|SENSEX',
      close: '83021.75000000',
      change_1y: change(null, null, 'No close is stored on 20 Nov 2025 or in the 7 days before it.'),
    }),
    MISSING_BANK,
  ],
  vix: index('INDIA VIX', 'India VIX', {
    close: '12.30000000',
    change_1d: change('-3.1000', '2026-11-19'),
    range_1y: {
      since: '2025-11-20',
      sessions: 248,
      partial: false,
      high: '23.10000000',
      high_day: '2026-03-02',
      low: '9.70000000',
      low_day: '2026-06-01',
      from_high: '-46.75',
      from_low: '26.80',
    },
    range_position: '19.4029850746',
  }),
  flows: [
    {
      participant: 'fii',
      segment: 'NSE_EQ|CASH',
      unit: 'INR crore',
      source: 'upstox',
      day: '2026-11-20',
      latest: {
        buy: '23596.4',
        sell: '13287.98',
        net: '10308.42',
        known_from: '2026-11-20T19:00:01+05:30',
        artifact_id: 31,
      },
      sum_20: '-4512.3',
      sum_from: '2026-10-23',
      missing: null,
    },
    {
      participant: 'dii',
      segment: 'NSE_EQ|CASH',
      unit: 'INR crore',
      source: 'upstox',
      day: '2026-11-20',
      latest: {
        buy: '18492.63',
        sell: '23352.43',
        net: '-4859.8',
        known_from: '2026-11-20T19:00:01+05:30',
        artifact_id: 32,
      },
      sum_20: null,
      sum_from: null,
      missing: 'Only 5 sessions are stored, so no 20-session sum.',
    },
  ],
  not_built: [
    { name: 'Next RBI policy date', reason: 'Needs the RBI decision: the source for the policy calendar is not chosen yet.' },
  ],
}

function flowDay(day: string, n: number): FlowDay {
  const figure = (net: string) => ({ buy: '1000', sell: '1000', net, known_from: '2026-11-20T19:00:01+05:30', artifact_id: 31 })
  return {
    day,
    fii: figure(String(n * 100 - 1500)),
    dii: figure(String(900 - n * 50)),
    fii_sum_20: n >= 20 ? String(n * 10) : null,
    dii_sum_20: n >= 20 ? String(-n * 5) : null,
  }
}

function sessions(count: number): string[] {
  const days: string[] = []
  const at = new Date(Date.UTC(2026, 9, 1))
  while (days.length < count) {
    if (at.getUTCDay() % 6 !== 0) days.push(at.toISOString().slice(0, 10))
    at.setUTCDate(at.getUTCDate() + 1)
  }
  return days
}

const FLOWS: MarketFlows = {
  segment: 'NSE_EQ|CASH',
  unit: 'INR crore',
  source: 'upstox',
  sessions: 60,
  days: sessions(36).map((day, n) => flowDay(day, n + 1)),
}

function json(body: unknown) {
  return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })
}

function stubApi(strip: MarketStrip = STRIP, flows: MarketFlows = FLOWS) {
  const fetchMock = vi.fn((request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/macro/series') return Promise.resolve(json([]))
    if (url.pathname === '/api/market/strip') return Promise.resolve(json(strip))
    if (url.pathname === '/api/market/flows') return Promise.resolve(json(flows))
    return Promise.resolve(new Response('not found', { status: 404 }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

let resize: ((width: number) => void) | undefined

class FakeResizeObserver {
  private readonly callback: ResizeObserverCallback
  constructor(callback: ResizeObserverCallback) {
    this.callback = callback
  }
  observe() {
    resize = (width) => this.callback([{ contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver)
  }
  disconnect() {}
}

afterEach(() => {
  resize = undefined
})

async function tile(list: string, name: string) {
  const tiles = await screen.findByRole('list', { name: list })
  const heading = within(tiles).getByRole('heading', { name })
  return within(heading.closest('li')!)
}

describe('Market strip', () => {
  it('shows each index close with its changes, as-of and source', async () => {
    stubApi()
    renderApp('/market')

    const nifty = await tile('Indices', 'Nifty 50')
    expect(nifty.getByText('26,068.15')).toBeInTheDocument()
    expect(nifty.getByText('+0.45%')).toBeInTheDocument()
    expect(nifty.getByText('−1.20%')).toBeInTheDocument()
    expect(nifty.getByText('+10.50%')).toBeInTheDocument()
    expect(nifty.getByText('Close of 20 Nov 2026 · Upstox')).toBeInTheDocument()

    const sensex = await tile('Indices', 'BSE Sensex')
    expect(sensex.getByText('83,021.75')).toBeInTheDocument()
    expect(sensex.getByText('No close is stored on 20 Nov 2025 or in the 7 days before it.')).toBeInTheDocument()
  })

  it('places VIX in its own 1-year range', async () => {
    stubApi()
    renderApp('/market')

    const vix = await tile('Indices', 'India VIX')
    expect(vix.getByText('12.30')).toBeInTheDocument()
    expect(vix.getByText('−3.10%')).toBeInTheDocument()
    expect(vix.getByText(/1-year range/)).toHaveTextContent('1-year range 9.70 to 23.10')
    expect(vix.getByText('19% of the way from the low to the high')).toBeInTheDocument()
  })

  it('shows the latest FII and DII nets in crore with their 20-session sums', async () => {
    stubApi()
    renderApp('/market')

    const fii = await tile('FII and DII flows', 'FII net, cash market')
    expect(fii.getByText('+₹10,308.42 Cr')).toBeInTheDocument()
    expect(fii.getByText('₹23,596.40 Cr')).toBeInTheDocument()
    expect(fii.getByText('−₹4,512.30 Cr')).toBeInTheDocument()
    expect(fii.getByText('Session of 20 Nov 2026, sum from 23 Oct 2026 · Upstox')).toBeInTheDocument()

    const dii = await tile('FII and DII flows', 'DII net, cash market')
    expect(dii.getByText('−₹4,859.80 Cr')).toBeInTheDocument()
    expect(dii.getByText('Only 5 sessions are stored, so no 20-session sum.')).toBeInTheDocument()
  })

  it('names what is missing and what is not built, each with its reason', async () => {
    stubApi()
    renderApp('/market')

    const bank = await tile('Indices', 'Nifty Bank')
    expect(bank.getByText(MISSING_BANK.missing!)).toBeInTheDocument()
    const notBuilt = within(screen.getByRole('region', { name: 'Not built yet' }))
    expect(notBuilt.queryByText('Nifty P/E:')).not.toBeInTheDocument()
    expect(notBuilt.getByText('Next RBI policy date:')).toBeInTheDocument()
    expect(notBuilt.getByText(/Needs the RBI decision/)).toBeInTheDocument()
  })

  it('says when nothing is stored yet', async () => {
    const empty: MarketStrip = {
      ...STRIP,
      indices: [MISSING_BANK],
      vix: { ...MISSING_BANK, code: 'INDIA VIX', name: 'India VIX' },
      flows: STRIP.flows.map((flow) => ({
        ...flow,
        day: null,
        latest: null,
        sum_20: null,
        missing: 'No figures are stored yet. The fii_dii job fetches them at 19:00 IST.',
      })),
    }
    stubApi(empty, { ...FLOWS, days: [] })
    renderApp('/market')

    expect((await tile('FII and DII flows', 'FII net, cash market')).getByText(/No figures are stored yet/)).toBeInTheDocument()
    expect((await tile('Indices', 'India VIX')).getByText(MISSING_BANK.missing!)).toBeInTheDocument()
    expect(await screen.findByText('No FII or DII figures are stored yet.')).toBeInTheDocument()
  })
})

describe('FII and DII flows chart', () => {
  async function chart() {
    return screen.findByRole('img', { name: /^FII and DII daily net buying/ })
  }

  it('draws each session as two bars and the 20-session sums as two labelled lines, with a table', async () => {
    stubApi()
    renderApp('/market')

    const drawing = await chart()
    expect(drawing).toHaveAccessibleName(
      'FII and DII daily net buying in the NSE cash market, in rupees crore, from 1 Oct 2026 to 19 Nov 2026, 36 sessions. On 19 Nov 2026: FII net +₹2,100.00 Cr, 20-session sum +₹360.00 Cr; DII net −₹900.00 Cr, 20-session sum −₹180.00 Cr.',
    )
    expect(drawing.querySelectorAll('rect[data-series="fii"]')).toHaveLength(36)
    expect(drawing.querySelectorAll('rect[data-series="dii"]')).toHaveLength(36)
    expect(drawing.querySelectorAll('path[data-series]')).toHaveLength(2)
    expect([...drawing.querySelectorAll('text')].map((text) => text.textContent)).toEqual(expect.arrayContaining(['FII', 'DII']))
    const table = screen.getByRole('table', { name: 'FII and DII net buying by session, ₹ crore' })
    expect(within(table).getAllByRole('row')).toHaveLength(37)
    expect(within(table).getByRole('row', { name: /^19 Nov 2026/ })).toHaveTextContent('₹2,100.00 Cr₹360.00 Cr−₹900.00 Cr−₹180.00 Cr')
  })

  it('reads a session from the keyboard and asks for a longer window', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi()
    renderApp('/market')

    const drawing = await chart()
    act(() => drawing.focus())
    await user.keyboard('{ArrowLeft}')
    const readout = within(document.getElementById(drawing.getAttribute('aria-describedby')!)!)
    expect(readout.getByText('18 Nov 2026')).toBeInTheDocument()
    expect(readout.getByText('+₹2,000.00 Cr')).toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Window'), '120')
    const asked = fetchMock.mock.calls.map(([request]) => new URL(request.url)).filter((url) => url.pathname === '/api/market/flows')
    expect(asked.map((url) => url.searchParams.get('days'))).toEqual(['60', '120'])
  })

  it('draws inside a 320 px screen, bars and labels within the measured width', async () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    stubApi()
    renderApp('/market')
    const drawing = await chart()
    act(() => resize?.(256))

    expect(drawing).toHaveAttribute('width', '256')
    const right = (rect: Element) => Number(rect.getAttribute('x')) + Number(rect.getAttribute('width'))
    for (const bar of drawing.querySelectorAll('rect')) {
      expect(Number(bar.getAttribute('x'))).toBeGreaterThanOrEqual(0)
      expect(right(bar)).toBeLessThanOrEqual(256)
    }
    for (const text of drawing.querySelectorAll('text')) {
      expect(Number(text.getAttribute('x'))).toBeLessThanOrEqual(256 - 16)
    }
  })
})

const NIFTY_LIVE = { price: '26100.50', previous_close: '26068.15', traded_at: '2026-11-23T10:00:00+05:30', quantity: null }
const VIX_LIVE = { price: '12.95', previous_close: '12.30', traded_at: '2026-11-23T10:00:01+05:30', quantity: null }

function sendLive(event: LiveEvent) {
  act(() => FakeEventSource.latest().send(event))
}

describe('Live strip', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the close until the feed sends a newer trade, then the live level and its 1-day change', async () => {
    stubApi()
    renderApp('/market')
    const nifty = await tile('Indices', 'Nifty 50')
    expect(nifty.getByText('Close of 20 Nov 2026 · Upstox')).toBeInTheDocument()

    sendLive({ type: 'snapshot', quotes: { 'index:NIFTY 50': NIFTY_LIVE, 'index:INDIA VIX': VIX_LIVE }, feed: feed('live') })

    expect(nifty.getByText('26,100.50')).toBeInTheDocument()
    expect(nifty.getByText('+0.12%')).toBeInTheDocument()
    expect(nifty.getByText('−1.20%')).toBeInTheDocument()
    expect(nifty.getByText('Live · 10:00:00 IST · Upstox')).toBeInTheDocument()
    expect(nifty.getByText('1 month and 1 year from the close of 20 Nov 2026')).toBeInTheDocument()
    const vix = await tile('Indices', 'India VIX')
    expect(vix.getByText('12.95')).toBeInTheDocument()
    expect(vix.getByText('+5.28%')).toBeInTheDocument()

    sendLive({ type: 'quotes', quotes: { 'index:NIFTY 50': { ...NIFTY_LIVE, price: '26000.00', traded_at: '2026-11-23T10:00:05+05:30' } } })
    expect(nifty.getByText('26,000.00')).toBeInTheDocument()
    expect(nifty.getByText('−0.26%')).toBeInTheDocument()
    expect(vix.getByText('12.95')).toBeInTheDocument()
  })

  it('marks the last trade stale since the last frame when the feed stops', async () => {
    stubApi()
    renderApp('/market')
    const nifty = await tile('Indices', 'Nifty 50')
    sendLive({ type: 'snapshot', quotes: { 'index:NIFTY 50': NIFTY_LIVE }, feed: feed('live') })

    sendLive({ type: 'feed', feed: feed('backoff', '2026-11-23T11:02:13+05:30') })

    expect(nifty.getByText('26,100.50')).toBeInTheDocument()
    expect(nifty.getByText('Last trade 10:00:00 IST · stale since 11:02:13 IST · Upstox')).toBeInTheDocument()
  })

  it('falls back to the close when a snapshot no longer has the name', async () => {
    stubApi()
    renderApp('/market')
    const nifty = await tile('Indices', 'Nifty 50')
    sendLive({ type: 'snapshot', quotes: { 'index:NIFTY 50': NIFTY_LIVE }, feed: feed('live') })
    expect(nifty.getByText('26,100.50')).toBeInTheDocument()

    sendLive({ type: 'snapshot', quotes: {}, feed: feed('live') })

    expect(nifty.getByText('26,068.15')).toBeInTheDocument()
    expect(nifty.getByText('Close of 20 Nov 2026 · Upstox')).toBeInTheDocument()
  })

  it('opens one stream for every tile on the screen', async () => {
    stubApi()
    renderApp('/market')
    await tile('Indices', 'Nifty 50')

    expect(FakeEventSource.opened).toHaveLength(1)
    expect(FakeEventSource.latest().url).toBe('/api/live')
  })

  it('keeps the stream open moving to another screen with live tiles, and closes it on one without', async () => {
    stubApi()
    const { router } = renderApp('/market')
    await tile('Indices', 'Nifty 50')

    await act(() => router.navigate('/'))
    await screen.findByRole('list', { name: 'Market strip' })
    expect(FakeEventSource.opened).toHaveLength(1)
    expect(FakeEventSource.open()).toHaveLength(1)

    await act(() => router.navigate('/funds'))
    expect(FakeEventSource.open()).toHaveLength(0)
  })

  it('reconnects after a failure on the backoff, waiting longer each time it fails again', async () => {
    const fetchMock = stubApi()
    renderApp('/market')
    await tile('Indices', 'Nifty 50')
    vi.useFakeTimers()

    act(() => FakeEventSource.latest().fail())
    expect(FakeEventSource.open()).toHaveLength(0)
    expect(fetchMock.mock.calls.some(([request]) => new URL(request.url).pathname === '/api/feed')).toBe(true)
    act(() => vi.advanceTimersByTime(999))
    expect(FakeEventSource.opened).toHaveLength(1)
    act(() => vi.advanceTimersByTime(1))
    expect(FakeEventSource.opened).toHaveLength(2)

    act(() => FakeEventSource.latest().fail())
    act(() => vi.advanceTimersByTime(1_999))
    expect(FakeEventSource.opened).toHaveLength(2)
    act(() => vi.advanceTimersByTime(1))
    expect(FakeEventSource.open()).toHaveLength(1)
  })

  it('closes the stream while the tab is hidden and reopens it when shown', async () => {
    stubApi()
    renderApp('/market')
    await tile('Indices', 'Nifty 50')
    const hidden = vi.spyOn(document, 'hidden', 'get')

    hidden.mockReturnValue(true)
    act(() => document.dispatchEvent(new Event('visibilitychange')))
    expect(FakeEventSource.open()).toHaveLength(0)

    hidden.mockReturnValue(false)
    act(() => document.dispatchEvent(new Event('visibilitychange')))
    expect(FakeEventSource.open()).toHaveLength(1)
    hidden.mockRestore()
  })
})
