import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { LedgerAccount, LedgerAction, LedgerTransaction, ListedSplitBonus } from '../api/ledger'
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
    confirmed_at: '2026-11-20T10:30:00+05:30',
    source: 'manual',
    raw_artifact_id: 12,
  },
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
    raw_artifact_id: 40,
    entered_id: null,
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
      if (key === 'GET /api/ledger/instruments') {
        return json([{ isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries Ltd', asset_class: 'equity', has_bars: true }])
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
    await user.click(await form.findByRole('button', { name: 'Use the split with ex-date 2 Jun 2026' }))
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

  it('says the statement imports need a real file', async () => {
    stubApi()
    renderApp('/import')
    expect(await screen.findByRole('heading', { name: 'CAS statement' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Groww trade history' })).toBeInTheDocument()
    expect(screen.getAllByText('Needs a real file from you')).toHaveLength(2)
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
