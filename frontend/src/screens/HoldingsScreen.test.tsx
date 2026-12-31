import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Holding, HoldingLots, Holdings, HoldingTotals, Xirr } from '../api/holdings'
import type { LiveQuote } from '../api/live'
import { FakeEventSource, feed } from '../test/eventSource'
import { renderApp } from '../test/renderApp'

const XIRR: Xirr = {
  percent: '24.1234',
  reason: null,
  flows: [
    { on: '2025-01-10', amount: '-10010.0000', what: 'Buy 10 (transaction 1)' },
    { on: '2025-09-01', amount: '5196.0000', what: 'Sell 4 (transaction 2)' },
    { on: '2026-11-20', amount: '7500.0000', what: 'Value today' },
  ],
  npv_residual: '0.0000000001',
}

function holding(overrides: Partial<Holding> = {}): Holding {
  return {
    key: 'INE002A01018',
    isin: 'INE002A01018',
    amfi_code: null,
    symbol: 'RELIANCE',
    name: 'Reliance Industries Ltd',
    asset_class: 'equity',
    quantity: '6',
    cost: '6000.0000',
    fees: '6.0000',
    invested: '6006.0000',
    price: { kind: 'close', value: '1250.00000000', day: '2026-11-19', stale: null },
    missing_price: null,
    value: '7500.0000',
    gain: '1494.0000',
    gain_percent: '24.8751',
    weight: '60.0000',
    realised_gain: '1192.0000',
    income: '0.0000',
    income_tds: '0.0000',
    payouts: 0,
    open_lots: 1,
    xirr: XIRR,
    issues: [],
    day_change: null,
    day_change_missing: null,
    class_confirmed: null,
    pending_actions: [],
    reconciliation: null,
    ...overrides,
  }
}

const NO_PRICE = 'No daily bar is stored for TCS. The daily bars job fetches every held share and ETF Upstox lists, so it arrives with its next run.'

function totals(overrides: Partial<HoldingTotals> = {}): HoldingTotals {
  return {
    invested: '10006.0000',
    value: '12500.0000',
    priced_invested: '10006.0000',
    gain: '2494.0000',
    gain_percent: '24.9250',
    unpriced: 0,
    xirr: { ...XIRR, percent: '18.5000' },
    day_change: null,
    day_change_percent: null,
    day_change_counted: 0,
    day_change_left_out: 0,
    income: '0.0000',
    income_tds: '0.0000',
    without_lots: 0,
    without_lots_value: '0.0000',
    without_lots_unpriced: 0,
    ...overrides,
  }
}

const HOLDINGS: Holdings = {
  as_of: '2026-11-20',
  totals: totals({ unpriced: 1 }),
  accounts: [
    {
      account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
      totals: totals(),
      without_lots: [],
      holdings: [
        holding(),
        holding({
          key: 'INE467B01029',
          isin: 'INE467B01029',
          symbol: 'TCS',
          name: 'Tata Consultancy Services Ltd',
          price: null,
          missing_price: NO_PRICE,
          value: null,
          gain: null,
          gain_percent: null,
          weight: null,
          xirr: { percent: null, reason: NO_PRICE, flows: [], npv_residual: null },
        }),
      ],
    },
    {
      account: { id: 2, kind: 'folio', institution: 'Test AMC', number: '123/45' },
      totals: totals(),
      without_lots: [],
      holdings: [
        holding({
          key: '120503',
          isin: null,
          amfi_code: 120503,
          symbol: null,
          name: 'Tax Saver Fund - Direct Growth',
          asset_class: 'equity_oriented_fund',
          quantity: '100.500000',
          price: { kind: 'nav', value: '50.00000000', day: '2026-11-19', stale: 'The latest stored NAV is from 1 Nov 2026, more than 7 days ago.' },
          weight: '40.0000',
        }),
      ],
    },
  ],
}

const LOTS: HoldingLots = {
  key: 'INE002A01018',
  isin: 'INE002A01018',
  amfi_code: null,
  symbol: 'RELIANCE',
  name: 'Reliance Industries Ltd',
  tax_asset_class: 'listed_equity_share',
  tax_class_reason: null,
  as_of: '2026-11-20',
  accounts: [
    {
      account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
      lock_in_months: null,
      issues: [],
      open_lots: [
        {
          origin: 'Buy on 10 Jan 2025 (transaction 1)',
          acquired_on: '2025-01-10',
          available_from: '2025-01-10',
          original_quantity: '10.000000',
          remaining_quantity: '6.000000',
          unit_cost: '1000.00000000',
          remaining_cost: '6000.0000',
          remaining_fees: '6.0000',
          stt_paid: true,
          locked_until: null,
          months_held: 22,
          days_held: 679,
          term: { term: 'long', rule_code: 'listed_equity_share.ltcg.2024-07-23', long_term_from: '2026-01-11', reason: null, recheck_due: false },
          days_to_long_term: 0,
        },
        {
          origin: 'Buy on 20 Nov 2025 (transaction 3)',
          acquired_on: '2025-11-20',
          available_from: '2025-11-20',
          original_quantity: '5.000000',
          remaining_quantity: '5.000000',
          unit_cost: '1100.00000000',
          remaining_cost: '5500.0000',
          remaining_fees: '0.0000',
          stt_paid: true,
          locked_until: null,
          months_held: 12,
          days_held: 365,
          term: { term: 'short', rule_code: 'listed_equity_share.stcg.2024-07-23', long_term_from: '2026-11-21', reason: null, recheck_due: false },
          days_to_long_term: 1,
        },
      ],
      matches: [
        {
          sale_transaction_id: 2,
          origin: 'Buy on 10 Jan 2025 (transaction 1)',
          acquired_on: '2025-01-10',
          sold_on: '2025-09-01',
          quantity: '4.000000',
          proceeds: '5200.0000',
          sale_fees: '4.0000',
          cost: '4000.0000',
          acquisition_fees: '4.0000',
          gain: '1192.0000',
          term: { term: 'short', rule_code: 'listed_equity_share.stcg.2024-07-23', long_term_from: '2026-01-11', reason: null, recheck_due: false },
        },
      ],
    },
  ],
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(holdings: Holdings = HOLDINGS, session: { opens_at: string; closes_at: string } | null = null) {
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      asked.push(`${url.pathname}${url.search}`)
      if (url.pathname === '/api/holdings') return json(holdings)
      if (url.pathname === '/api/calendar') return json({ today_session: session })
      if (url.pathname === '/api/holdings/INE002A01018/lots') return json(LOTS)
      return json({ detail: 'Not found' }, 404)
    }),
  )
  return asked
}

describe('Holdings', () => {
  it('shows each account with its holdings, totals and badges', async () => {
    stubApi()
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    const reliance = within(demat.getByRole('row', { name: /Reliance Industries Ltd/ }))
    expect(reliance.getByText('₹6,006.00')).toBeInTheDocument()
    expect(reliance.getByText('Close ₹1,250.00')).toBeInTheDocument()
    expect(reliance.getByText('₹7,500.00')).toBeInTheDocument()
    expect(reliance.getByText('+₹1,494.00')).toBeInTheDocument()
    expect(reliance.getByText('+24.88%')).toBeInTheDocument()
    expect(reliance.getByText('60.0%')).toBeInTheDocument()
    expect(reliance.getByText('RELIANCE · Equity')).toBeInTheDocument()

    const fund = within(screen.getByRole('table', { name: 'Holdings in Test AMC folio 123/45' }))
    expect(fund.getByText('AMFI 120503 · Equity-oriented fund')).toBeInTheDocument()
    expect(fund.getByText('100.500000')).toBeInTheDocument()
    expect(fund.getByText('Stale')).toBeInTheDocument()
    expect(screen.getByText(/1 holding has no price and is left out of the value and the gain\./)).toBeInTheDocument()
  })

  it('says a holding has no price instead of showing zero', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    const tcs = within(demat.getByRole('row', { name: /Tata Consultancy/ }))
    expect(tcs.getByText('No price')).toBeInTheDocument()
    expect(tcs.getByText('No value')).toBeInTheDocument()
    expect(tcs.queryByText('₹0.00')).not.toBeInTheDocument()
    const notes = within(screen.getByRole('region', { name: 'Notes on Groww demat, Main' }))
    expect(notes.getByText(new RegExp('No daily bar is stored for TCS'))).toBeInTheDocument()

    await user.click(tcs.getByRole('button', { name: 'XIRR of TCS, how was this calculated' }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getAllByText(NO_PRICE).length).toBeGreaterThan(0)
  })

  it('opens the working of a value and an XIRR', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    await user.click(demat.getByRole('button', { name: 'Value of RELIANCE, how was this calculated' }))
    let drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('6 × ₹1,250.00')).toBeInTheDocument()
    expect(drawer.getByText('Stored Upstox daily close, as of 19 Nov 2026')).toBeInTheDocument()
    await user.click(drawer.getByRole('button', { name: 'Close' }))

    await user.click(demat.getByRole('button', { name: 'XIRR of RELIANCE, how was this calculated' }))
    drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('1. Buy 10 (transaction 1)')).toBeInTheDocument()
    expect(drawer.getByText('−₹10,010.00')).toBeInTheDocument()
    expect(drawer.getByText('3. Value today')).toBeInTheDocument()
    expect(drawer.getAllByText('+24.12%').length).toBeGreaterThan(0)
  })

  it('opens a holding’s lots with their terms, the days to long-term and the realised matches', async () => {
    const asked = stubApi()
    const user = userEvent.setup()
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    await user.click(demat.getByRole('button', { name: 'Lots of RELIANCE' }))
    const sheet = within(await screen.findByRole('dialog', { name: 'Lots of RELIANCE' }))
    const lots = within(await sheet.findByRole('list', { name: 'Open lots' }))
    expect(lots.getAllByRole('listitem')).toHaveLength(2)
    expect(lots.getByText('Long-term')).toBeInTheDocument()
    expect(lots.getByText('Short-term')).toBeInTheDocument()
    expect(lots.getByText('21 Nov 2026, in 1 day')).toBeInTheDocument()
    expect(lots.getByText('11 Jan 2026, already')).toBeInTheDocument()
    expect(lots.getByText('12 months (365 days)')).toBeInTheDocument()
    const realised = within(sheet.getByRole('table', { name: 'Realised matches' }))
    expect(realised.getByText('+₹1,192.00')).toBeInTheDocument()
    expect(asked).toContain('/api/holdings/INE002A01018/lots?account_id=1')
  })

  it('shows income received with its payouts and TDS, and XIRR counts them gross', async () => {
    const paid = holding({
      income: '1000.0000',
      income_tds: '100.0000',
      payouts: 1,
      xirr: {
        percent: '5.1249',
        reason: null,
        flows: [
          { on: '2024-11-20', amount: '-10000.0000', what: 'Buy 1000 (transaction 1)' },
          { on: '2025-11-20', amount: '1000.0000', what: 'Dividend, gross before ₹100 TDS (payout 1)' },
          { on: '2026-11-20', amount: '10000.0000', what: 'Value today' },
        ],
        npv_residual: '0.0000000001',
      },
    })
    stubApi({
      ...HOLDINGS,
      totals: totals({ income: '1000.0000', income_tds: '100.0000' }),
      accounts: [{ ...HOLDINGS.accounts[0]!, holdings: [paid] }],
    })
    const user = userEvent.setup()
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    await user.click(demat.getByRole('button', { name: 'Income received from RELIANCE, how was this calculated' }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('1. Dividend, gross before ₹100 TDS (payout 1)')).toBeInTheDocument()
    expect(drawer.getByText('₹100.00')).toBeInTheDocument()
    await user.click(drawer.getByRole('button', { name: 'Close' }))
    expect(screen.getAllByText('TDS ₹100.00').length).toBeGreaterThan(0)
  })

  it('marks a holding that does not match Groww and lists Groww holdings with no lots apart', async () => {
    const synced = '2026-11-20'
    stubApi({
      as_of: '2026-11-20',
      totals: totals({ without_lots: 2, without_lots_value: '10400.0000', without_lots_unpriced: 1 }),
      accounts: [
        {
          account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
          totals: totals({ without_lots: 2, without_lots_value: '10400.0000', without_lots_unpriced: 1 }),
          holdings: [
            holding({ reconciliation: { status: 'unreconciled', broker_quantity: '9', lots_quantity: '6', as_of: synced } }),
            holding({
              key: 'INE467B01029',
              isin: 'INE467B01029',
              symbol: 'TCS',
              name: 'Tata Consultancy Services Ltd',
              reconciliation: { status: 'reconciled', broker_quantity: '6', lots_quantity: '6', as_of: synced },
            }),
          ],
          without_lots: [
            {
              key: 'INE000B01012',
              isin: 'INE000B01012',
              symbol: 'BETA',
              name: 'Beta Test Ltd',
              asset_class: 'equity',
              quantity: '4',
              average_price: '2500.50000000',
              price: { kind: 'close', value: '2600.00000000', day: '2026-11-19', stale: null },
              missing_price: null,
              value: '10400.0000',
              reconciliation: { status: 'no_lots', broker_quantity: '4', lots_quantity: null, as_of: synced },
            },
            {
              key: 'INE000C01013',
              isin: 'INE000C01013',
              symbol: 'GAMMA',
              name: 'Gamma Test Ltd',
              asset_class: 'equity',
              quantity: '2',
              average_price: '30.00000000',
              price: null,
              missing_price: 'No daily bar is stored for GAMMA.',
              value: null,
              reconciliation: { status: 'no_lots', broker_quantity: '2', lots_quantity: null, as_of: synced },
            },
          ],
        },
      ],
    })
    renderApp('/portfolio')

    const demat = within(await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' }))
    const reliance = within(demat.getByRole('row', { name: /Reliance Industries Ltd/ }))
    expect(reliance.getByText('Unreconciled')).toBeInTheDocument()
    expect(within(demat.getByRole('row', { name: /Tata Consultancy/ })).getByText('Matches Groww')).toBeInTheDocument()
    const notes = within(screen.getByRole('region', { name: 'Notes on Groww demat, Main' }))
    expect(
      notes.getByText(/Groww reported 9 units on 20 Nov 2026 and the open lots hold 6, so the sell preview is off until they agree\./),
    ).toBeInTheDocument()

    const unlotted = within(screen.getByRole('table', { name: 'Groww holdings in Groww demat, Main without lots' }))
    const beta = within(unlotted.getByRole('row', { name: /Beta Test Ltd/ }))
    expect(beta.getByText('Lots not imported yet')).toBeInTheDocument()
    expect(beta.getByText('₹2,500.50')).toBeInTheDocument()
    expect(beta.getByText('₹10,400.00')).toBeInTheDocument()
    const gamma = within(unlotted.getByRole('row', { name: /Gamma Test Ltd/ }))
    expect(gamma.getByText('No value')).toBeInTheDocument()
    expect(gamma.queryByText('₹0.00')).not.toBeInTheDocument()
    expect(screen.getAllByText(/Groww also lists 2 holdings with no lots yet/).length).toBeGreaterThan(0)
  })

  it('says where holdings come from when nothing is held', async () => {
    stubApi({ as_of: '2026-11-20', accounts: [], totals: totals({ value: null, invested: '0', gain: null }) })
    renderApp('/portfolio')
    const empty = (await screen.findByText('No holdings yet')).parentElement
    expect(empty).not.toBeNull()
    expect(empty).toHaveTextContent('Holdings arrive with the daily Groww sync.')
    expect(empty).toHaveTextContent('upload the Groww trade export on this page')
    expect(within(empty!).queryByRole('link')).not.toBeInTheDocument()
  })
})

describe('Holdings at live prices', () => {
  const SESSION = { opens_at: '2026-11-20T09:15:00+05:30', closes_at: '2026-11-20T15:30:00+05:30' }
  const AT = '2026-11-20T10:59:50+05:30'
  let cached: () => unknown[] = () => []

  afterEach(() => {
    vi.useRealTimers()
  })

  async function show(session: typeof SESSION | null, quote: Partial<LiveQuote> = {}, nse: 'NORMAL_OPEN' | 'NORMAL_CLOSE' = 'NORMAL_OPEN') {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-20T11:00:00+05:30'))
    stubApi(HOLDINGS, session)
    const app = renderApp('/portfolio')
    const table = await screen.findByRole('table', { name: 'Holdings in Groww demat, Main' })
    await act(async () => {})
    cached = () => app.queryClient.getQueryCache().findAll({ queryKey: ['holdings'] }).map((query) => query.state.data)
    const live = feed('live', AT)
    const quotes = { 'isin:INE002A01018': { price: '1300.00', previous_close: '1250.00', traded_at: AT, quantity: 1, circuit: null, ...quote } }
    act(() => FakeEventSource.latest().send({ type: 'snapshot', book_visible: true, quotes, feed: { ...live, status: { ...live.status!, nse, written_at: AT } } }))
    return within(within(table).getByRole('row', { name: /Reliance/ }))
  }

  it('shows the value and gain at the live price, with the arithmetic behind them', async () => {
    const row = await show(SESSION)
    expect(row.getByText('₹7,800.00')).toBeInTheDocument()
    expect(row.getByText('+₹1,794.00')).toBeInTheDocument()
    expect(row.getByText('Live · 10:59:50 IST')).toBeInTheDocument()
    expect(screen.getByText(/^1 holding is valued at the live price/)).toBeInTheDocument()
    await userEvent.click(row.getByRole('button', { name: /^Value of RELIANCE/ }))
    expect(within(screen.getByRole('dialog')).getByText('6 × ₹1,300.00')).toBeInTheDocument()
  })

  it('takes the quantities, costs and gains off the page and out of the cache when the stream says the portfolio is hidden', async () => {
    const row = await show(SESSION)
    expect(row.getByText('+₹1,794.00')).toBeInTheDocument()
    expect(cached()).toEqual([HOLDINGS])

    act(() => FakeEventSource.latest().send({ type: 'snapshot', book_visible: false, quotes: {}, feed: feed('live', AT) }))

    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    await act(async () => {})
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(/Reliance|6,006|7,800|1,794|7,500|1,494/)
    expect(cached().filter((data) => data !== undefined)).toEqual([])
  })

  it('says the market is closed when the calendar has no session, and tells no big move', async () => {
    const row = await show(null, { price: '1100.00' })
    expect(row.getByText('Market closed · last trade 20 Nov 2026, 10:59 IST')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
  })

  it('tells a fall of 8% or more on a holding', async () => {
    await show(SESSION, { price: '1150.00' })
    expect(within(screen.getByRole('region', { name: 'Big moves now' })).getByRole('listitem')).toHaveTextContent('RELIANCE Down ▼−8.0% since the previous close')
  })

  it('tells no big move once NSE says the market is closed, though the calendar has it open', async () => {
    const row = await show(SESSION, { price: '1150.00', circuit: 'lower' }, 'NORMAL_CLOSE')
    expect(row.getByText('Live · 10:59:50 IST')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
  })

  it('keeps the stored value when NSE’s previous close is missing, since a split could explain the price', async () => {
    const row = await show(SESSION, { price: '625.00', previous_close: null })
    expect(row.getByText('₹7,500.00')).toBeInTheDocument()
    expect(row.queryByText(/^Live/)).not.toBeInTheDocument()
    expect(screen.queryByText(/^1 holding is valued/)).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Big moves now' })).not.toBeInTheDocument()
  })
})
