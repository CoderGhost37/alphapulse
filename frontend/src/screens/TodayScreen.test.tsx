import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CandidateBoard } from '../api/candidates'
import type { Holding, Holdings, HoldingTotals } from '../api/holdings'
import type { MarketStrip, StripIndex } from '../api/market'
import type { NewsItem, NewsPage } from '../api/news'
import type { ResearchRun, ResearchRunSummary, SectorScore } from '../api/sectors'
import type { Suggestions } from '../api/suggestions'
import type { Connection, Job } from '../api/system'
import type { TaxRule } from '../api/tax'
import type { Valuation } from '../api/valuation'
import type { Prices, Watchlist, WatchlistRow } from '../api/watchlist'
import { FakeEventSource, feed } from '../test/eventSource'
import { renderApp } from '../test/renderApp'
import { EMPTY_VALUATION, SHORT_VALUATION, VALUATION } from '../test/valuation'

function change(percent: string | null) {
  return { percent, wanted: '2026-11-19', base_day: percent === null ? null : '2026-11-19', base_close: null, reason: percent === null ? 'No close is stored on 19 Nov 2026.' : null }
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
    change_1d: change('0.4512'),
    change_1m: change('-1.2034'),
    change_1y: change('10.5000'),
    range_1y: null,
    range_position: null,
    missing: null,
    ...overrides,
  }
}

const STRIP: MarketStrip = {
  as_of: '2026-11-21T09:00:00+05:30',
  indices: [
    index('NIFTY 50', 'Nifty 50'),
    index('SENSEX', 'BSE Sensex', { close: '83021.75000000', change_1d: change('-0.2100') }),
    index('NIFTY BANK', 'Nifty Bank', { close: '58111.00000000' }),
  ],
  vix: index('INDIA VIX', 'India VIX', { close: '12.30000000', change_1d: change('-3.1000') }),
  flows: [
    {
      participant: 'fii',
      segment: 'NSE_EQ|CASH',
      unit: 'INR crore',
      source: 'upstox',
      day: '2026-11-20',
      latest: { buy: '23596.4', sell: '13287.98', net: '10308.42', known_from: '2026-11-20T19:00:01+05:30', artifact_id: 31 },
      sum_20: '-4512.3',
      sum_from: '2026-10-23',
      missing: null,
    },
    {
      participant: 'dii',
      segment: 'NSE_EQ|CASH',
      unit: 'INR crore',
      source: 'upstox',
      day: null,
      latest: null,
      sum_20: null,
      sum_from: null,
      missing: 'No DII figure is stored yet. The market flows job reads it at 19:00 IST.',
    },
  ],
  not_built: [{ name: 'Next RBI policy date', reason: 'Needs the RBI decision.' }],
}

const XIRR = { percent: '18.5000', reason: null, flows: [], npv_residual: '0' }

function holding(overrides: Partial<Holding> = {}): Holding {
  return {
    key: 'INE002A01018',
    isin: 'INE002A01018',
    amfi_code: null,
    symbol: 'RELIANCE',
    name: 'Reliance Industries Ltd',
    asset_class: 'equity',
    quantity: '10',
    cost: '10000.0000',
    fees: '0.0000',
    invested: '10000.0000',
    price: { kind: 'close', value: '1250.00000000', day: '2026-11-20', stale: null },
    missing_price: null,
    value: '12500.0000',
    gain: '2500.0000',
    gain_percent: '25.0000',
    weight: '50.0000',
    realised_gain: '0.0000',
    income: '0.0000',
    income_tds: '0.0000',
    payouts: 0,
    open_lots: 1,
    xirr: XIRR,
    issues: [],
    day_change: { previous: '1200.00000000', previous_day: '2026-11-19', amount: '500.0000', percent: '4.1667' },
    day_change_missing: null,
    class_confirmed: null,
    pending_actions: [],
    reconciliation: null,
    ...overrides,
  }
}

function totals(overrides: Partial<HoldingTotals> = {}): HoldingTotals {
  return {
    invested: '20000.0000',
    value: '25000.0000',
    priced_invested: '20000.0000',
    gain: '5000.0000',
    gain_percent: '25.0000',
    unpriced: 0,
    xirr: XIRR,
    day_change: '500.0000',
    day_change_percent: '2.0408',
    day_change_counted: 1,
    day_change_left_out: 1,
    income: '0.0000',
    income_tds: '0.0000',
    without_lots: 0,
    without_lots_value: '0.0000',
    without_lots_unpriced: 0,
    ...overrides,
  }
}

const FUND = holding({
  key: '120503',
  isin: null,
  amfi_code: 120503,
  symbol: null,
  name: 'Tax Saver Fund',
  asset_class: 'equity_oriented_fund',
  quantity: '250.000000',
  price: { kind: 'nav', value: '50.0000', day: '2026-11-01', stale: 'The latest stored NAV is from 1 Nov 2026, more than 7 days ago.' },
  day_change: null,
  day_change_missing: 'The latest price is from 1 Nov 2026, more than 7 days old.',
  class_confirmed: false,
})

function book(rows: Holding[], overrides: Partial<HoldingTotals> = {}): Holdings {
  return {
    as_of: '2026-11-21',
    totals: totals(overrides),
    accounts: [{ account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' }, totals: totals(overrides), holdings: rows, without_lots: [] }],
  }
}

const HOLDINGS = book([holding({ pending_actions: ['Upstox lists a 1:2 split with ex-date 2 Jun 2026 that is not entered.'] }), FUND])

function job(name: string, status: 'succeeded' | 'failed'): Job {
  return {
    name,
    description: name,
    schedule: '0 7 * * *',
    timezone: 'Asia/Kolkata',
    trading_days_only: false,
    catch_up_seconds: null,
    next_run_at: null,
    pending_run_id: null,
    last_succeeded_at: null,
    last_run: {
      id: 1,
      job_name: name,
      status,
      trigger: 'scheduled',
      requested_at: '2026-11-21T07:00:00+05:30',
      scheduled_for: null,
      started_at: null,
      finished_at: null,
      duration_seconds: null,
      rows_changed: null,
      error: null,
    },
  }
}

const JOBS = [job('daily_bars', 'failed'), job('news_upstox', 'succeeded'), job('heartbeat', 'succeeded')]

function connection(state: Connection['state'], daysLeft: number | null = 287): Connection {
  return {
    provider: 'upstox',
    state,
    checked_at: '2026-11-21T07:00:00+05:30',
    expires_at: '2027-09-03T03:30:00+05:30',
    days_left: daysLeft,
    http_status: 200,
    detail: null,
    check_job: 'upstox_token_check',
    synced_at: null,
    holdings: null,
  }
}

function rule(code: string, status: TaxRule['status']): TaxRule {
  return { code, status } as TaxRule
}

const RULES = { rules: [rule('111A', 'verified'), rule('GOLD-ETF', 'needs_review'), rule('SILVER-ETF', 'needs_review')], seeded: 3 }

function watched(symbol: string, percent: string | null): WatchlistRow {
  const prices = { close: '100.00000000', day: '2026-11-20', change_1d: change(percent) } as unknown as Prices
  return {
    isin: `INE${symbol.padEnd(9, '0')}`,
    symbol,
    name: `${symbol} Ltd`,
    asset_class: 'equity',
    book: 'long_term',
    origin: 'manual',
    candidate_state: null,
    added_at: '2026-11-01T10:00:00+05:30',
    note: null,
    sector_code: null,
    sector_name: null,
    missing: null,
    prices,
  }
}

const MOVES = ['5.1', '4.2', '3.3', '2.4', '1.5', '0.6', '-0.7', '-1.8', '-2.9']
const WATCHLIST: Watchlist = {
  as_of: '2026-11-21',
  cap: 100,
  watched: MOVES.length + 1,
  books: [{ book: 'long_term', rows: [...MOVES.map((move, n) => watched(`UP${n}`.replace('UP', move.startsWith('-') ? 'DN' : 'UP'), move)), watched('FLAT', null)] }],
}

const RUN_SUMMARY: ResearchRunSummary = {
  id: 9,
  taken_at: '2026-11-20T21:00:00+05:30',
  by_schedule: false,
  method: 'z/1',
  factors_built: 5,
  factors_scored: 5,
  factors_total: 7,
  factors_weighted: 5,
  sectors_partial: 0,
}

function sector(code: string, name: string, composite: string | null, stage: SectorScore['stage']['value']): SectorScore {
  return { sector_code: code, sector_name: name, composite, stage: { value: stage, detail: stage ? null : 'Too few weeks.' } } as SectorScore
}

const RUN = {
  run: RUN_SUMMARY,
  against: null,
  sectors: [
    sector('IT', 'Information technology', '0.4000', 'starting'),
    sector('BANK', 'Banks', '1.5000', 'underway'),
    sector('AUTO', 'Autos', '-0.2000', 'fading'),
    sector('MEDIA', 'Media', null, null),
  ],
} as unknown as ResearchRun

function boardRow(symbol: string, state: CandidateBoard['groups'][number]['state'], onShortlist: boolean) {
  return {
    isin: `INE${symbol.padEnd(9, '0')}`,
    symbol,
    name: symbol,
    sector_code: 'BANK',
    sector_name: 'Banks',
    state,
    on_shortlist: onShortlist,
    run_id: 9,
    started_at: null,
    changed_at: null,
    reject_reason: null,
  }
}

const BOARD: CandidateBoard = {
  run: { id: 9, taken_at: '2026-11-20T21:00:00+05:30' },
  groups: [
    { state: 'screened', rows: [boardRow('A', 'screened', true), boardRow('B', 'screened', true)] },
    { state: 'researching', rows: [boardRow('C', 'researching', true)] },
    { state: 'candidate', rows: [boardRow('D', 'candidate', false)] },
    { state: 'watchlist', rows: [] },
    { state: 'rejected', rows: [boardRow('E', 'rejected', true)] },
  ],
}

function story(n: number): NewsItem {
  return {
    id: n,
    source: 'upstox',
    heading: `Story ${n}`,
    summary: `Summary ${n}`,
    link: `https://upstox.com/news/${n}`,
    published_at: `2026-11-20T${String(10 + (n % 10)).padStart(2, '0')}:00:00+05:30`,
    published_sent: true,
    fetched_at: '2026-11-20T20:00:00+05:30',
    names: [{ isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries Ltd' }],
  }
}

function news(items: NewsItem[], followed = 1): NewsPage {
  return {
    items,
    total: items.length,
    next_offset: null,
    sources: [{ source: 'upstox', label: 'Upstox', url: null }],
    followed: followed
      ? [{ isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries Ltd', held: true, watched: false, candidate_state: null }]
      : [],
  }
}

interface Api {
  strip: MarketStrip
  holdings: Holdings
  jobs: Job[]
  connections: Connection[]
  rules: typeof RULES
  watchlist: Watchlist
  runs: ResearchRunSummary[]
  run: ResearchRun
  board: CandidateBoard
  news: NewsPage
  valuation: Valuation
  suggestions: Suggestions
}

const OPEN_SUGGESTIONS: Suggestions = {
  as_of: '2026-11-21T09:00:00+05:30',
  counts: { open: 4, snoozed: 1, acted: 2, dismissed: 0 },
  suggestions: [1, 2, 3].map((n) => ({
    id: n,
    kind: 'data_health',
    state: 'open',
    snoozed_until: null,
    headline: `The job_${n} job failed`,
    action: 'Open the job on System, read the error and fix what it names, then run the job again.',
    created_at: '2026-11-21T08:00:00+05:30',
    state_changed_at: '2026-11-21T08:00:00+05:30',
    note: null,
    event: null,
    health: { reason: 'job_failed', job: `job_${n}`, run_id: n, error: 'RuntimeError: boom', failed_at: '2026-11-21T07:59:00+05:30' },
    notifications: [],
  })),
}

const FULL: Api = {
  strip: STRIP,
  holdings: HOLDINGS,
  jobs: JOBS,
  connections: [connection('expiring', 12)],
  rules: RULES,
  watchlist: WATCHLIST,
  runs: [RUN_SUMMARY],
  run: RUN,
  board: BOARD,
  news: news(Array.from({ length: 10 }, (_, n) => story(n + 1))),
  valuation: VALUATION,
  suggestions: OPEN_SUGGESTIONS,
}

const EMPTY: Api = {
  strip: {
    ...STRIP,
    indices: STRIP.indices.map((item) => index(item.code, item.name, { day: null, close: null, change_1d: null, missing: 'No daily bars are stored yet.' })),
    vix: index('INDIA VIX', 'India VIX', { day: null, close: null, change_1d: null, missing: 'No daily bars are stored yet.' }),
    flows: STRIP.flows.map((flow) => ({ ...flow, day: null, latest: null, sum_20: null, missing: 'No figure is stored yet.' })),
  },
  holdings: { as_of: '2026-11-21', totals: totals({ value: null, gain: null, gain_percent: null, day_change: null, day_change_percent: null, day_change_counted: 0, day_change_left_out: 0 }), accounts: [] },
  jobs: JOBS.slice(1),
  connections: [connection('ok')],
  rules: { rules: [rule('111A', 'verified')], seeded: 1 },
  watchlist: { as_of: '2026-11-21', cap: 100, watched: 0, books: [] },
  runs: [],
  run: RUN,
  board: { run: null, groups: BOARD.groups.map((group) => ({ ...group, rows: [] })) },
  news: news([], 0),
  valuation: EMPTY_VALUATION,
  suggestions: { ...OPEN_SUGGESTIONS, counts: { open: 0, snoozed: 0, acted: 0, dismissed: 0 }, suggestions: [] },
}

const ROUTES: Record<string, keyof Api> = {
  '/api/market/strip': 'strip',
  '/api/holdings': 'holdings',
  '/api/jobs': 'jobs',
  '/api/connections': 'connections',
  '/api/tax/rules': 'rules',
  '/api/watchlist': 'watchlist',
  '/api/sectors/runs': 'runs',
  '/api/sectors/runs/9': 'run',
  '/api/candidates': 'board',
  '/api/news': 'news',
  '/api/market/valuation': 'valuation',
  '/api/suggestions': 'suggestions',
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function stubApi(api: Api, failing: readonly (keyof Api)[] = []) {
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      asked.push(`${url.pathname}${url.search}`)
      const name = ROUTES[url.pathname]
      if (name === undefined) return json({ detail: 'Not found' }, 404)
      if (failing.includes(name)) return json({ detail: 'Broken' }, 500)
      if (name === 'runs') return json({ runs: api.runs })
      if (name === 'connections') return json({ connections: api.connections })
      return json(api[name])
    }),
  )
  return asked
}

async function card(title: string) {
  return within((await screen.findByRole('heading', { level: 2, name: title })).closest('section') as HTMLElement)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Today', () => {
  it('shows the compact market strip with each as-of and what is not built', async () => {
    stubApi(FULL)
    renderApp('/')

    const strip = within(await screen.findByRole('list', { name: 'Market strip' }))
    const tiles = strip.getAllByRole('listitem')
    expect(tiles.map((tile) => within(tile).getByRole('heading').textContent)).toEqual([
      'Nifty 50',
      'BSE Sensex',
      'India VIX',
      'FII net, cash',
      'DII net, cash',
      'Nifty 50 P/E',
    ])
    expect(tiles[0]).toHaveTextContent('26,068.15')
    expect(tiles[0]).toHaveTextContent('Up ▲+0.45%')
    expect(tiles[0]).toHaveTextContent('Close of 20 Nov 2026 · Upstox')
    expect(tiles[3]).toHaveTextContent('Session of 20 Nov 2026')
    expect(tiles[4]).toHaveTextContent('No DII figure is stored yet.')
    const notBuilt = within(screen.getByRole('list', { name: 'Not built yet' }))
    expect(notBuilt.getAllByRole('listitem')).toHaveLength(1)
    expect(notBuilt.getByText(/Next RBI policy date, not built:/)).toBeInTheDocument()
    expect((await card('Market')).getByRole('link', { name: 'Full strip on Market' })).toHaveAttribute('href', '/market')
  })

  it('shows an index live from the feed in market hours', async () => {
    stubApi(FULL)
    renderApp('/')
    const strip = within(await screen.findByRole('list', { name: 'Market strip' }))
    const nifty = strip.getAllByRole('listitem')[0]!

    const quote = { price: '26100.50', previous_close: '26068.15', traded_at: '2026-11-23T10:00:00+05:30', quantity: null }
    act(() => FakeEventSource.latest().send({ type: 'snapshot', quotes: { 'index:NIFTY 50': quote }, feed: feed('live') }))

    expect(nifty).toHaveTextContent('26,100.50')
    expect(nifty).toHaveTextContent('Up ▲+0.12%')
    expect(nifty).toHaveTextContent('Live · 10:00:00 IST · Upstox')
  })

  it('shows Nifty 50 P/E against its whole stored history, with P/B and yield, each opening its working', async () => {
    const user = userEvent.setup()
    stubApi(FULL)
    renderApp('/')

    const strip = within(await screen.findByRole('list', { name: 'Market strip' }))
    const pe = within((await strip.findByRole('heading', { name: 'Nifty 50 P/E' })).closest('li') as HTMLElement)
    expect(await pe.findByRole('button', { name: 'NIFTY 50 P/E 22.45: how was this calculated' })).toBeInTheDocument()
    expect(pe.getByText(/^Percentile/)).toHaveTextContent('Percentile 62.0 of 3712 days, median 21.40')
    expect(pe.getByRole('button', { name: /P\/B 3.61/ })).toHaveTextContent('3.61')
    expect(pe.getByRole('button', { name: /Dividend yield 1.28%/ })).toHaveTextContent('1.28%')
    expect(pe.getByText('Day of 20 Nov 2026 · NSE Indices')).toBeInTheDocument()

    await user.click(pe.getByRole('button', { name: /Dividend yield/ }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('NIFTY 50 Dividend yield against its own history')).toBeInTheDocument()
  })

  it('says the P/E is stale with its date', async () => {
    stubApi({ ...FULL, valuation: SHORT_VALUATION })
    renderApp('/')

    const strip = within(await screen.findByRole('list', { name: 'Market strip' }))
    const pe = within((await strip.findByRole('heading', { name: 'Nifty 50 P/E' })).closest('li') as HTMLElement)
    expect(await pe.findByText(/^Stale: The latest stored day is 13 Nov 2026/)).toBeInTheDocument()
  })

  it('shows the book with its day change, gain and XIRR, each with its as-of', async () => {
    stubApi(FULL)
    renderApp('/')

    const book = await card('Your book')
    const value = (await book.findByText('Value')).closest('div') as HTMLElement
    expect(value).toHaveTextContent('₹25,000.00')
    expect(value).toHaveTextContent('2 of 2 holdings priced, at prices of 1 Nov 2026 to 20 Nov 2026.')
    const day = book.getByText('Day change').closest('div') as HTMLElement
    expect(day).toHaveTextContent('Up ▲+₹500.00')
    expect(day).toHaveTextContent('Up ▲+2.04%')
    expect(day).toHaveTextContent('Latest close or NAV of 20 Nov 2026 against the one before (19 Nov 2026), for 1 of 2 holdings.')
    expect(day).toHaveTextContent('1 without a fresh price or an earlier one is left out.')
    const gain = book.getByText('Unrealised gain').closest('div') as HTMLElement
    expect(gain).toHaveTextContent('Up ▲+₹5,000.00')
    expect(gain).toHaveTextContent('₹20,000.00 invested in the priced holdings')
    const xirr = book.getByText('XIRR, a year').closest('div') as HTMLElement
    expect(xirr).toHaveTextContent('Up ▲+18.50%')
    expect(xirr).toHaveTextContent('closed by the value on 21 Nov 2026')
    expect(book.getByRole('link', { name: 'Holdings' })).toHaveAttribute('href', '/holdings')
  })

  it('says why the book has no value when nothing is priced', async () => {
    const unpriced = holding({ price: null, missing_price: 'No daily bar is stored for RELIANCE.', value: null, gain: null, gain_percent: null, weight: null, day_change: null, day_change_missing: 'There is no price, so there is no day change.' })
    const reason = '1 holding has no price, so the total has no value today to close the flows.'
    stubApi({
      ...FULL,
      holdings: book([unpriced], { value: null, gain: null, gain_percent: null, unpriced: 1, priced_invested: '0.0000', xirr: { ...XIRR, percent: null, reason }, day_change: null, day_change_percent: null, day_change_counted: 0, day_change_left_out: 1 }),
    })
    renderApp('/')

    const figures = await card('Your book')
    expect((await figures.findByText('Value')).closest('div')).toHaveTextContent('No value')
    expect(figures.getByText('Value').closest('div')).toHaveTextContent('None of the 1 holdings has a price yet. 1 without a price is left out.')
    expect(figures.getByText('Day change').closest('div')).toHaveTextContent('No holding has a fresh price with one stored before it.')
    expect(figures.getByText('Unrealised gain').closest('div')).toHaveTextContent('No holding is priced.')
    expect(figures.getByText('XIRR, a year').closest('div')).toHaveTextContent(reason)
    const attention = await card('Needs attention')
    expect(attention.getByText('1 holding has no price, so the total leaves it out')).toBeInTheDocument()
  })

  it('lists what needs attention, each linked to where it is fixed', async () => {
    stubApi(FULL)
    renderApp('/')

    const list = within(await screen.findByRole('list', { name: 'Needs attention' }))
    const items = list.getAllByRole('listitem')
    const read = items.map((item) => [
      item.querySelector('p')?.textContent,
      within(item).getByRole('link').getAttribute('href'),
    ])
    expect(read).toEqual([
      ['1 of 3 jobs failed on their last run', '/system'],
      ['Upstox token: expiring soon', '/system'],
      ['1 holding has a price more than 7 days old', '/holdings'],
      ['RELIANCE: a corporate action is not confirmed', '/import'],
      ['1 scheme held has its tax class to review, so the sell preview cannot estimate its tax', '/settings'],
      ['2 of 3 tax rules need review', '/settings'],
    ])
    expect(items[0]).toHaveTextContent('daily_bars')
    expect(items[1]).toHaveTextContent('12 days left.')
    expect(items[1]).toHaveTextContent('Generate a new Analytics Token')
    expect(items[2]).toHaveTextContent('Tax Saver Fund, NAV of 1 Nov 2026')
    expect(items[3]).toHaveTextContent('1:2 split with ex-date 2 Jun 2026')
    expect(items[4]).toHaveTextContent('Tax Saver Fund. A SEBI category that does not settle the tax class needs one set with Set class')
  })

  it('names a Groww sync that failed, holdings that do not match Groww and Groww holdings with no lots', async () => {
    const reconciled = holding({ reconciliation: { status: 'unreconciled', broker_quantity: '9', lots_quantity: '6', as_of: '2026-11-21' } })
    stubApi({
      ...EMPTY,
      holdings: book([reconciled], { without_lots: 3, without_lots_value: '1000.0000' }),
      connections: [
        connection('ok'),
        {
          ...connection('needs_approval', null),
          provider: 'groww',
          check_job: 'groww_holdings',
          expires_at: null,
          http_status: 400,
          detail: 'Groww refused the login: Approve the key',
        },
      ],
    })
    renderApp('/')

    const list = within(await screen.findByRole('list', { name: 'Needs attention' }))
    const titles = list.getAllByRole('listitem').map((item) => item.querySelector('p')?.textContent)
    expect(titles).toEqual([
      'Groww sync: needs approval',
      '1 holding does not match Groww, so the sell preview is off for it',
      '3 Groww holdings have no lots yet',
    ])
    expect(list.getAllByRole('listitem')[0]).toHaveTextContent('approve the API key on the Groww Cloud keys page')
    expect(list.getAllByRole('listitem')[1]).toHaveTextContent('RELIANCE, Groww 9 against lots 6')
    const yourBook = await card('Your book')
    expect(yourBook.getByText(/Groww lists 3 holdings with no lots yet/)).toBeInTheDocument()
  })

  it('shows the open suggestions count and the newest three, linked to the inbox', async () => {
    const asked = stubApi(FULL)
    renderApp('/')

    const suggestions = await card('Suggestions')
    expect(await suggestions.findByText('open')).toHaveTextContent('4 open')
    const newest = within(suggestions.getByRole('list', { name: 'Newest open suggestions' }))
    expect(newest.getAllByRole('listitem').map((item) => item.querySelector('strong')?.textContent)).toEqual([
      'The job_1 job failed',
      'The job_2 job failed',
      'The job_3 job failed',
    ])
    expect(suggestions.getByRole('link', { name: 'Inbox' })).toHaveAttribute('href', '/suggestions')
    expect(asked).toContain('/api/suggestions?state=open&limit=3')
  })

  it('shows the watchlist movers, up to five each way, largest first', async () => {
    stubApi(FULL)
    renderApp('/')

    await card('Watchlist movers')
    const up = within(await screen.findByRole('region', { name: 'Up' }))
    const down = within(screen.getByRole('region', { name: 'Down' }))
    const symbols = (list: typeof up) => list.getAllByRole('listitem').map((item) => item.querySelector('strong')?.textContent)
    expect(symbols(up)).toEqual(['UP0', 'UP1', 'UP2', 'UP3', 'UP4'])
    expect(symbols(down)).toEqual(['DN8', 'DN7', 'DN6'])
    expect(up.getAllByRole('listitem')[0]).toHaveTextContent('Up ▲+5.10%')
    expect(up.getAllByRole('listitem')[0]).toHaveTextContent('close of 20 Nov 2026')
    expect(down.getAllByRole('listitem')[0]).toHaveTextContent('Down ▼−2.90%')
  })

  it('shows the funnel: the run, its top sectors with their stage, the shortlist and the board', async () => {
    stubApi(FULL)
    renderApp('/')

    const funnel = await card('Funnel')
    const sectors = within(await screen.findByRole('region', { name: 'Top sectors' }))
    expect(sectors.getByRole('heading', { level: 3 })).toHaveTextContent('Top sectors, run of 20 Nov 2026, 21:00 IST')
    expect((await sectors.findAllByRole('listitem')).map((item) => item.textContent)).toEqual([
      'Banks+1.50Underway',
      'Information technology+0.40Starting',
      'Autos−0.20Fading',
    ])
    expect(sectors.getByRole('link', { name: 'All sectors' })).toHaveAttribute('href', '/sectors')
    const board = within(screen.getByRole('region', { name: 'Shortlist and candidates' }))
    expect((await board.findByText(/on the shortlist/)).closest('p')).toHaveTextContent('4 names are on the shortlist of the run of 20 Nov 2026.')
    expect(board.getByRole('link', { name: 'Screen' })).toHaveAttribute('href', '/screen')
    const counts = Object.fromEntries(
      board.getAllByRole('term').map((term) => [term.textContent, term.nextElementSibling?.textContent]),
    )
    expect(counts).toEqual({ Screened: '2', Researching: '1', Candidate: '1', Watchlist: '0', Rejected: '1' })
    expect(funnel.getByRole('link', { name: 'Candidates' })).toHaveAttribute('href', '/candidates')
  })

  it('shows up to ten headlines from Upstox for the last 7 days, with links', async () => {
    const asked = stubApi(FULL)
    renderApp('/')

    const headlines = await card('Headlines')
    expect(await headlines.findAllByRole('article')).toHaveLength(10)
    expect(headlines.getByRole('link', { name: /^Story 1\b/ })).toHaveAttribute('href', 'https://upstox.com/news/1')
    expect(headlines.queryByText('Summary 1')).not.toBeInTheDocument()
    expect(asked).toContain('/api/news?days=7&source=upstox&limit=10')
    expect(headlines.getByRole('link', { name: 'All news' })).toHaveAttribute('href', '/news')
  })

  it('says why each section is empty', async () => {
    stubApi(EMPTY)
    renderApp('/')

    const strip = within(await screen.findByRole('list', { name: 'Market strip' }))
    expect(strip.getAllByText('No daily bars are stored yet.')).toHaveLength(3)
    const pe = within(strip.getByRole('heading', { name: 'Nifty 50 P/E' }).closest('li') as HTMLElement)
    expect(await pe.findByText('Upload the Nifty 50 P/E history from niftyindices.com.')).toBeInTheDocument()
    expect(pe.getByText('Download the table as CSV.')).toBeInTheDocument()
    expect(pe.getByRole('link', { name: 'Upload on Market' })).toHaveAttribute('href', '/market')
    const book = await card('Your book')
    expect(await book.findByText(/No holdings yet: enter them on/)).toBeInTheDocument()
    expect(book.getByRole('link', { name: 'Import' })).toHaveAttribute('href', '/import')
    expect(await (await card('Needs attention')).findByText('Nothing needs you')).toBeInTheDocument()
    expect(await (await card('Suggestions')).findByText('Nothing open')).toBeInTheDocument()
    expect(await (await card('Watchlist movers')).findByText('Nothing is on the watchlist')).toBeInTheDocument()
    const funnel = await card('Funnel')
    expect(await funnel.findByText('No research run yet')).toBeInTheDocument()
    expect(funnel.getByRole('link', { name: 'Sectors' })).toHaveAttribute('href', '/sectors')
    expect(await funnel.findByText('No shortlist without a research run.')).toBeInTheDocument()
    const headlines = await card('Headlines')
    expect(await headlines.findByText('No headlines in the last 7 days')).toBeInTheDocument()
    expect(headlines.getByText(/No name is held, watched or in research/)).toBeInTheDocument()
  })

  it('says when no watched name has a 1-day change yet', async () => {
    stubApi({ ...FULL, watchlist: { ...WATCHLIST, books: [{ book: 'long_term', rows: [watched('NEW', null)] }] } })
    renderApp('/')

    expect(await (await card('Watchlist movers')).findByText(/None of the 1 watched names has a 1-day change yet/)).toBeInTheDocument()
  })

  it('shows a failed section on its own and still renders the others', async () => {
    stubApi(FULL, ['strip', 'holdings', 'watchlist', 'runs', 'board', 'news', 'suggestions'])
    renderApp('/')

    expect(await (await card('Suggestions')).findByRole('alert')).toHaveTextContent('The suggestions could not be loaded.')
    expect(await (await card('Market')).findByRole('alert')).toHaveTextContent('The market strip could not be loaded.')
    expect(await (await card('Your book')).findByRole('alert')).toHaveTextContent('The holdings could not be loaded.')
    expect(await (await card('Watchlist movers')).findByRole('alert')).toHaveTextContent('The watchlist could not be loaded.')
    const funnel = await card('Funnel')
    expect(await funnel.findByText('The research runs could not be loaded.')).toBeInTheDocument()
    expect(await funnel.findByText('The candidate board could not be loaded.')).toBeInTheDocument()
    expect(await (await card('Headlines')).findByRole('alert')).toHaveTextContent('The headlines could not be loaded.')

    const attention = await card('Needs attention')
    expect(await attention.findByText('Holdings could not be checked: The holdings could not be loaded.')).toBeInTheDocument()
    expect(attention.getByText('1 of 3 jobs failed on their last run')).toBeInTheDocument()
    expect(attention.queryByText('Nothing needs you')).not.toBeInTheDocument()
  })

  it('reports a failed attention source and keeps the rest of the list', async () => {
    stubApi(FULL, ['jobs', 'connections', 'rules'])
    renderApp('/')

    const attention = await card('Needs attention')
    expect(await attention.findByText('Jobs could not be checked: The jobs could not be loaded.')).toBeInTheDocument()
    expect(await attention.findByText('Connections could not be checked: The connections could not be loaded.')).toBeInTheDocument()
    expect(await attention.findByText('Tax rules could not be checked: The tax rules could not be loaded.')).toBeInTheDocument()
    expect(await attention.findByText('RELIANCE: a corporate action is not confirmed')).toBeInTheDocument()
  })
})
