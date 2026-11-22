import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Holdings } from '../api/holdings'
import type { ImportedActionFile, LedgerAccount, LedgerAction, LedgerTransaction, ListedSplitBonus, Payout } from '../api/ledger'
import { renderApp } from '../test/renderApp'
import { amountOf } from './ledgerLabels'

const ACCOUNTS: LedgerAccount[] = [
  { id: 1, kind: 'demat', institution: 'Groww', number: 'Main', transactions: 1 },
  { id: 2, kind: 'folio', institution: 'Test AMC', number: '123/45', transactions: 0 },
]

const TRANSACTIONS: LedgerTransaction[] = [
  {
    id: 7,
    account_id: 1,
    isin: 'INE002A01018',
    amfi_code: null,
    label: 'RELIANCE',
    type: 'buy',
    trade_date: '2025-01-10',
    quantity: '10',
    price: '1000.00000000',
    amount: '10000.0000',
    fees: '10.0000',
    stt_paid: true,
    note: 'First buy',
    source: 'manual',
    editable: true,
  },
]

const ACTIONS: LedgerAction[] = [
  {
    id: 3,
    isin: 'INE002A01018',
    label: 'RELIANCE',
    type: 'bonus',
    ex_date: '2024-10-28',
    ratio_from: 1,
    ratio_to: 1,
    child_isin: null,
    child_label: null,
    cost_share_percent: null,
    confirmed_at: '2026-11-20T10:30:00+05:30',
    source: 'manual',
    raw_artifact_id: 12,
    matched_source: 'upstox',
  },
]

// Made-up companies for the demerger form.
const LISTED_SHARES = [
  { isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries Ltd', asset_class: 'equity', has_bars: true },
  { isin: 'INE0D0A01010', symbol: 'MOTHERCO', name: 'Motherco Ltd', asset_class: 'equity', has_bars: true },
  { isin: 'INE0D0B01018', symbol: 'SPUNCO', name: 'Spunco Ltd', asset_class: 'equity', has_bars: false },
]

const LISTED: ListedSplitBonus[] = [
  {
    type: 'split',
    ex_date: '2026-06-02',
    ratio_from: 1,
    ratio_to: 2,
    announced_on: '2026-04-20',
    record_date: '2026-06-02',
    details: 'Split from 10 to 5',
    known_from: '2026-11-20T00:00:00+05:30',
    source: 'upstox',
    raw_artifact_id: 40,
    entered_id: null,
    dispute: null,
  },
  {
    type: 'bonus',
    ex_date: '2024-10-28',
    ratio_from: 1,
    ratio_to: 1,
    source: 'nse_file',
    announced_on: null,
    record_date: '2024-10-28',
    details: 'Bonus 1:1',
    known_from: '2026-11-21T10:00:00+05:30',
    raw_artifact_id: 41,
    entered_id: null,
    dispute: null,
  },
]

const FILE: ImportedActionFile = {
  id: 1,
  file_name: 'CF-CA-equities.csv',
  uploaded_at: '2026-11-21T10:00:00+05:30',
  artifact: { id: 41, name: 'CF-CA-equities.csv', sha256: 'a'.repeat(64), fetched_at: '2026-11-21T10:00:00+05:30' },
  lines: 3,
  added: 1,
  already_stored: 0,
  listed_by_upstox: 0,
  dividends: 1,
  other: 0,
  problems: [{ line: 4, symbol: 'OLDNAME', purpose: 'Bonus 1:2', ex_date: '01-Jan-2020', reason: 'no instrument AlphaPulse keeps has the NSE symbol OLDNAME' }],
  disputes: [
    {
      isin: 'INE002A01018',
      label: 'RELIANCE',
      kind: 'split',
      text: 'Upstox lists a 2-for-1 split, ex-date 2 Jun 2026; an NSE file lists a 5-for-1 split, ex-date 2 Jun 2026. They disagree, so none is used',
      statements: [],
    },
  ],
}

const XIRR = { percent: null, reason: 'Not needed here.', flows: [], npv_residual: null }
const TOTALS = { invested: '10010.0000', value: '12500.0000', priced_invested: '10010.0000', gain: '2490.0000', gain_percent: '24.8751', unpriced: 0, xirr: XIRR, income: '0.0000', income_tds: '0.0000', day_change: null, day_change_percent: null, day_change_counted: 0, day_change_left_out: 0, without_lots: 0, without_lots_value: '0.0000', without_lots_unpriced: 0 }

const HOLDINGS: Holdings = {
  as_of: '2026-11-20',
  totals: TOTALS,
  accounts: [
    {
      account: { id: 2, kind: 'folio', institution: 'Test AMC', number: '123/45' },
      totals: TOTALS,
      without_lots: [],
      holdings: [
        {
          key: '140000',
          isin: null,
          amfi_code: 140000,
          symbol: null,
          name: 'Equity Fund IDCW',
          asset_class: 'equity_oriented_fund',
          quantity: '1000.000000',
          cost: '10000.0000',
          fees: '0.0000',
          invested: '10000.0000',
          price: { kind: 'nav', value: '10.00000000', day: '2026-11-20', stale: null },
          missing_price: null,
          value: '10000.0000',
          gain: '0.0000',
          gain_percent: '0.0000',
          weight: '100.0000',
          realised_gain: '0.0000',
          income: '0.0000',
          income_tds: '0.0000',
          payouts: 0,
          open_lots: 1,
          xirr: XIRR,
          issues: [],
          pending_actions: [],
          reconciliation: null,
          day_change: null,
          day_change_missing: 'Only one NAV is stored.',
          class_confirmed: true,
        },
      ],
    },
  ],
}

const PAYOUTS: Payout[] = [
  {
    id: 5,
    account_id: 2,
    isin: null,
    amfi_code: 140000,
    label: 'Equity Fund IDCW',
    paid_on: '2025-11-20',
    amount: '1000.0000',
    tds: '100.0000',
    received: '900.0000',
    source: 'manual',
    editable: true,
  },
]

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(refusals: Record<string, string> = {}) {
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/accounts') return json(ACCOUNTS)
      if (key === 'GET /api/transactions') return json(TRANSACTIONS)
      if (key === 'GET /api/corporate-actions') return json(ACTIONS)
      if (key === 'GET /api/corporate-actions/listed') return json(LISTED)
      if (key === 'GET /api/holdings') return json(HOLDINGS)
      if (key === 'GET /api/payouts') return json(PAYOUTS)
      if (key === 'GET /api/corporate-actions/files') return json([])
      if (key === 'GET /api/corporate-actions/disputes') return json([])
      if (key === 'POST /api/corporate-actions/files') {
        writes.push({ key: `${key}?${url.searchParams}`, body: [request.headers.get('content-type'), await request.text()] })
        return json(FILE, 201)
      }
      if (key === 'GET /api/ledger/instruments') {
        const q = (url.searchParams.get('q') ?? '').toLowerCase()
        return json(LISTED_SHARES.filter((share) => share.name.toLowerCase().includes(q)))
      }
      if (key === 'GET /api/ledger/schemes') {
        return json([{ amfi_code: 120503, name: 'Tax Saver Fund - Direct Growth', amc: 'Test AMC', plan: 'direct', option: 'Growth', category: 'Equity Scheme - ELSS', tax_class: 'equity_oriented_fund' }])
      }
      const body = request.method === 'DELETE' ? null : await request.json()
      writes.push({ key, body })
      if (refusals[key]) return json({ detail: refusals[key] }, 409)
      if (key === 'POST /api/accounts') return json({ id: 9, transactions: 0, ...(body as object) })
      if (key === 'POST /api/transactions') return json({ ...TRANSACTIONS[0], id: 8, ...(body as object), amount: '12345.5000' })
      if (key === 'POST /api/corporate-actions') return json({ ...ACTIONS[0], id: 4, ...(body as object) })
      if (key === 'POST /api/payouts') return json({ ...PAYOUTS[0], id: 6, ...(body as object) })
      if (key === 'PUT /api/payouts/5') return json({ ...PAYOUTS[0], ...(body as object) })
      if (request.method === 'DELETE') return new Response(null, { status: 204 })
      return json({})
    }),
  )
  return writes
}

describe('Import', () => {
  it('adds a demat account with no secret asked for', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Add an account' }))
    expect(form.getByText('A name for you, such as Main. Not the demat login.')).toBeInTheDocument()
    await user.type(form.getByLabelText('Broker'), 'Zerodha')
    await user.type(form.getByLabelText('Label'), 'Trading')
    await user.click(form.getByRole('button', { name: 'Add account' }))

    await waitFor(() => expect(writes).toEqual([{ key: 'POST /api/accounts', body: { kind: 'demat', institution: 'Zerodha', number: 'Trading' } }]))
    expect(await form.findByText('Zerodha demat, Trading is added.')).toBeInTheDocument()
    expect(screen.queryByLabelText(/password|pin/i)).not.toBeInTheDocument()
  })

  it('adds a buy with the amount worked out and every figure sent as a decimal string', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Add a transaction' }))
    await user.type(form.getByLabelText('Share or ETF'), 'reli')
    await user.click(await form.findByRole('button', { name: /Reliance Industries Ltd/ }))
    expect(form.getByText('Chosen: RELIANCE.')).toBeInTheDocument()
    expect(form.getByLabelText('STT paid on this trade')).toBeChecked()
    expect(within(form.getByLabelText('Type')).getAllByRole('option').map((option) => option.textContent)).toEqual(['Buy', 'Sell'])
    await user.clear(form.getByLabelText('Trade date'))
    await user.type(form.getByLabelText('Trade date'), '2025-01-10')
    await user.type(form.getByLabelText('Quantity'), '10')
    await user.type(form.getByLabelText('Price (₹ a unit)'), '1234.55')
    await user.clear(form.getByLabelText('Fees (₹)'))
    await user.type(form.getByLabelText('Fees (₹)'), '20.5')
    expect(form.getByText('Amount: ₹12,345.50 (quantity × price)')).toBeInTheDocument()
    expect(form.getByText(/Not STT: the Act allows no deduction for it/)).toBeInTheDocument()
    await user.click(form.getByRole('button', { name: 'Add transaction' }))

    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toEqual({
      key: 'POST /api/transactions',
      body: {
        account_id: 1,
        isin: 'INE002A01018',
        amfi_code: null,
        type: 'buy',
        trade_date: '2025-01-10',
        quantity: '10',
        price: '1234.55',
        fees: '20.5',
        stt_paid: true,
        note: '',
      },
    })
    expect(await form.findByText(/is in the ledger, and its lots are rebuilt\./)).toBeInTheDocument()
  })

  it('shows the reason when a sell is refused', async () => {
    const reason = 'The sell of 12 units on 10 Feb 2025 (transaction 9) would sell 2 units more than the lots hold that day, 10 units.'
    stubApi({ 'POST /api/transactions': reason })
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Add a transaction' }))
    await user.type(form.getByLabelText('Share or ETF'), 'reli')
    await user.click(await form.findByRole('button', { name: /Reliance Industries Ltd/ }))
    await user.selectOptions(form.getByLabelText('Type'), 'sell')
    await user.type(form.getByLabelText('Quantity'), '12')
    await user.type(form.getByLabelText('Price (₹ a unit)'), '1300')
    await user.click(form.getByRole('button', { name: 'Add transaction' }))

    expect(await form.findByRole('alert')).toHaveTextContent(reason)
  })

  it('offers fund types and the scheme search for a folio, with STT off', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Add a transaction' }))
    await user.selectOptions(form.getByLabelText('Account'), '2')
    expect(form.getByLabelText('STT paid on this trade')).not.toBeChecked()
    expect(within(form.getByLabelText('Type')).getAllByRole('option')).toHaveLength(5)
    await user.type(form.getByLabelText('Scheme (name or AMFI code)'), '120503')
    expect(await form.findByText('AMFI 120503 · Test AMC · Equity Scheme - ELSS')).toBeInTheDocument()
  })

  it('asks before deleting a transaction', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const table = within(await screen.findByRole('table', { name: 'Transactions' }))
    expect(table.getByText('Buy RELIANCE')).toBeInTheDocument()
    expect(table.getByText('First buy')).toBeInTheDocument()
    await user.click(table.getByRole('button', { name: 'Delete transaction 7' }))
    expect(writes).toEqual([])
    await user.click(table.getByRole('button', { name: 'Confirm delete transaction 7' }))
    await waitFor(() => expect(writes).toEqual([{ key: 'DELETE /api/transactions/7', body: null }]))
  })

  it('fills a split from what Upstox lists and sends it only when confirmed', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Confirm a corporate action' }))
    await user.type(form.getByLabelText('Share'), 'reli')
    await user.click(await form.findByRole('button', { name: /Reliance Industries Ltd/ }))
    await user.click(await form.findByRole('button', { name: 'Use the split with ex-date 2 Jun 2026 from Upstox' }))
    expect(writes).toEqual([])
    expect(form.getByLabelText('Ex-date')).toHaveValue('2026-06-02')
    expect(form.getByText('Every 1 shares held become 2.')).toBeInTheDocument()
    await user.click(form.getByRole('button', { name: 'Confirm split' }))

    await waitFor(() =>
      expect(writes).toEqual([
        { key: 'POST /api/corporate-actions', body: { isin: 'INE002A01018', type: 'split', ex_date: '2026-06-02', ratio_from: 1, ratio_to: 2 } },
      ]),
    )
    const entered = within(screen.getByRole('table', { name: 'Corporate actions entered' }))
    expect(entered.getByText(/matches Upstox/)).toBeInTheDocument()
  })

  it('confirms a demerger only with the company that left, the ratio and the cost share typed in', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Confirm a corporate action' }))
    await user.type(form.getByLabelText('Share'), 'mother')
    await user.click(await form.findByRole('button', { name: /Motherco Ltd/ }))
    await user.selectOptions(form.getByLabelText('Kind'), 'demerger')
    expect(form.getByLabelText('For every')).toHaveValue('')
    expect(form.getByLabelText('Allots')).toHaveValue('')
    await user.type(form.getByLabelText('Ex-date'), '2024-01-15')
    await user.type(form.getByLabelText('For every'), '2')
    await user.type(form.getByLabelText('Allots'), '1')
    const confirm = form.getByRole('button', { name: 'Confirm demerger' })
    expect(confirm).toBeDisabled()
    await user.type(form.getByLabelText('Share of the company that left'), 'spun')
    await user.click(await form.findByRole('button', { name: /Spunco Ltd/ }))
    expect(confirm).toBeDisabled()
    await user.type(form.getByLabelText('Cost that moves to the new shares, %'), '26.5125')
    expect(
      form.getByText(/Every 2 shares of MOTHERCO held at the start of the ex-date receive 1 of SPUNCO, and 26.5125% of each lot's cost moves to them\./),
    ).toBeInTheDocument()
    expect(writes).toEqual([])
    await user.click(confirm)

    await waitFor(() =>
      expect(writes).toEqual([
        {
          key: 'POST /api/corporate-actions',
          body: {
            isin: 'INE0D0A01010',
            type: 'demerger',
            ex_date: '2024-01-15',
            ratio_from: 2,
            ratio_to: 1,
            child_isin: 'INE0D0B01018',
            cost_share_percent: '26.5125',
          },
        },
      ]),
    )
  })

  it('lists a bonus from an uploaded NSE file beside what Upstox lists', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Confirm a corporate action' }))
    await user.type(form.getByLabelText('Share'), 'reli')
    await user.click(await form.findByRole('button', { name: /Reliance Industries Ltd/ }))
    expect(await form.findByText(/Bonus 1:1, ex-date 28 Oct 2024, from an NSE file/)).toBeInTheDocument()
    await user.click(form.getByRole('button', { name: 'Use the bonus with ex-date 28 Oct 2024 from an NSE file' }))
    expect(form.getByLabelText('Ex-date')).toHaveValue('2024-10-28')
    expect(form.getByText('Every 1 shares held receive 1 new shares at no cost.')).toBeInTheDocument()
  })

  it('uploads an NSE file as raw CSV and shows the lines it could not use and the disagreements', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Upload an NSE corporate actions file' }))
    const csv = '"SYMBOL","PURPOSE","EX-DATE"\n"RELIANCE","Bonus 1:1","28-Oct-2024"\n'
    await user.upload(form.getByLabelText('NSE corporate actions CSV'), new File([csv], 'CF-CA-equities.csv', { type: 'text/csv' }))
    await user.click(form.getByRole('button', { name: 'Upload' }))

    await waitFor(() =>
      expect(writes).toEqual([{ key: 'POST /api/corporate-actions/files?file_name=CF-CA-equities.csv', body: ['text/csv', csv] }]),
    )
    expect(await form.findByText('Loaded CF-CA-equities.csv: 1 split or bonus stored, 1 line not used.')).toBeInTheDocument()
    const unused = within(screen.getByRole('table', { name: 'Lines of CF-CA-equities.csv not used' }))
    expect(unused.getByText('no instrument AlphaPulse keeps has the NSE symbol OLDNAME')).toBeInTheDocument()
  })

  it('adds an IDCW payout to a held scheme with the amount and TDS as decimal strings', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/import')

    const form = within(await screen.findByRole('form', { name: 'Add a payout' }))
    await user.selectOptions(form.getByLabelText('Holding'), '2|140000')
    await user.clear(form.getByLabelText('Paid on'))
    await user.type(form.getByLabelText('Paid on'), '2025-11-20')
    await user.type(form.getByLabelText('Amount (₹, gross)'), '1000')
    await user.clear(form.getByLabelText('TDS (₹)'))
    await user.type(form.getByLabelText('TDS (₹)'), '100')
    expect(form.getByText('Received: ₹900.00 (amount − TDS)')).toBeInTheDocument()
    await user.click(form.getByRole('button', { name: 'Add payout' }))

    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toEqual({
      key: 'POST /api/payouts',
      body: { account_id: 2, isin: null, amfi_code: 140000, paid_on: '2025-11-20', amount: '1000', tds: '100' },
    })
    expect(await form.findByText(/is in the ledger\./)).toBeInTheDocument()
  })

  it('lists payouts and edits or deletes one only after asking', async () => {
    const writes = stubApi({ 'DELETE /api/payouts/5': 'Payout 5 came from cas, so only a new statement or import changes it.' })
    const user = userEvent.setup()
    renderApp('/import')

    const table = within(await screen.findByRole('table', { name: 'Payouts' }))
    expect(table.getByText('Equity Fund IDCW')).toBeInTheDocument()
    expect(table.getByText('₹900.00')).toBeInTheDocument()
    await user.click(table.getByRole('button', { name: 'Edit payout 5' }))
    const sheet = within(await screen.findByRole('dialog'))
    await user.clear(sheet.getByLabelText('TDS (₹)'))
    await user.type(sheet.getByLabelText('TDS (₹)'), '0')
    await user.click(sheet.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(writes).toContainEqual({ key: 'PUT /api/payouts/5', body: { paid_on: '2025-11-20', amount: '1000.0000', tds: '0' } }))

    await user.click(table.getByRole('button', { name: 'Delete payout 5' }))
    await user.click(table.getByRole('button', { name: 'Confirm delete payout 5' }))
    expect(await table.findByRole('alert')).toHaveTextContent('only a new statement or import changes it')
  })

  it('takes the Groww trade export and says the CAS import needs a real file', async () => {
    stubApi()
    renderApp('/import')
    expect(await screen.findByRole('heading', { name: 'CAS statement' })).toBeInTheDocument()
    expect(screen.getByRole('form', { name: 'Upload a Groww trade export' })).toBeInTheDocument()
    expect(screen.getAllByText('Needs a real file from you')).toHaveLength(1)
  })
})

describe('amountOf', () => {
  it('multiplies exactly and rounds half to even at four places', () => {
    expect(amountOf('10', '1234.55')).toBe('12345.5000')
    expect(amountOf('1', '12.34565')).toBe('12.3456')
    expect(amountOf('1', '12.34575')).toBe('12.3458')
    expect(amountOf('0.1', '0.2')).toBe('0.0200')
    expect(amountOf('1.5e3', '1')).toBeNull()
    expect(amountOf('', '1')).toBeNull()
  })
})
