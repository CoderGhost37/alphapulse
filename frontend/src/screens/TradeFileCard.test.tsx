import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Holdings } from '../api/holdings'
import type { TradeImport } from '../api/ledger'
import { renderApp } from '../test/renderApp'

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

const HOLDINGS: Holdings = {
  as_of: '2026-11-23',
  totals: {
    invested: '0.0000',
    value: null,
    priced_invested: '0.0000',
    gain: null,
    gain_percent: null,
    unpriced: 0,
    xirr: { percent: null, reason: 'Nothing is held.', flows: [], npv_residual: null },
    day_change: null,
    day_change_percent: null,
    day_change_counted: 0,
    day_change_left_out: 0,
    income: '0.0000',
    income_tds: '0.0000',
    without_lots: 0,
    without_lots_value: '0.0000',
    without_lots_unpriced: 0,
  },
  accounts: [],
}
HOLDINGS.accounts = [
  { account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' }, totals: HOLDINGS.totals, without_lots: [], holdings: [] },
]

function result(checkedOnly: boolean): TradeImport {
  return {
    checked_only: checkedOnly,
    raw_artifact_id: checkedOnly ? null : 12,
    period_start: '2026-04-01',
    period_end: '2026-11-22',
    rows: 4,
    executed: 3,
    not_executed: [{ status: 'Cancelled', rows: 1 }],
    earlier_files: 0,
    earlier_unreadable: 0,
    holdings_as_of: '2026-11-23',
    synced_at: '2026-11-23T08:50:00+05:30',
    imported: 1,
    already_imported: 0,
    skipped: 1,
    transactions_added: 2,
    instruments: [
      { isin: 'INE000A01011', symbol: 'ALPHA', name: 'ALPHA TEST LIMITED', verdict: 'imported', trades: 2, added: 2, quantity: '7', reason: null },
      {
        isin: 'INE000B01012',
        symbol: 'BETA',
        name: 'BETA TEST LIMITED',
        verdict: 'skipped',
        trades: 1,
        added: 0,
        quantity: null,
        reason: 'The trades on file end at 14 but Groww holds 30: export the earlier years too.',
      },
    ],
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(refusal: string | null = null) {
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/holdings') return json(HOLDINGS)
      if (key === 'POST /api/ledger/trade-files') {
        writes.push({ key: `${key}?${url.searchParams}`, body: [request.headers.get('content-type'), await request.text()] })
        if (refusal) return json({ detail: refusal }, 409)
        const check = url.searchParams.get('check') === 'true'
        return json(result(check), check ? 200 : 201)
      }
      return json({ detail: 'Not found' }, 404)
    }),
  )
  return writes
}

describe('Groww trade export on Holdings', () => {
  it('checks a file without writing, then imports it and lists each instrument with its reason', async () => {
    const writes = stubApi()
    const user = userEvent.setup()
    renderApp('/portfolio')

    const form = within(await screen.findByRole('form', { name: 'Upload a Groww trade export' }))
    expect(form.getByRole('button', { name: 'Import' })).toBeDisabled()
    await user.upload(form.getByLabelText('Groww stocks trade export (XLSX)'), new File(['workbook'], 'trades.xlsx', { type: XLSX }))
    await user.click(form.getByRole('button', { name: 'Check' }))

    expect(await screen.findByText(/Checked, nothing written: 1 instrument would be imported with 2 transactions, 0 already imported, 1 skipped\./)).toBeInTheDocument()
    const checked = within(screen.getByRole('table', { name: 'Instruments in the Groww trade export' }))
    expect(within(checked.getByRole('row', { name: /ALPHA/ })).getByText('Would import')).toBeInTheDocument()
    expect(
      within(checked.getByRole('row', { name: /BETA/ })).getByText('The trades on file end at 14 but Groww holds 30: export the earlier years too.'),
    ).toBeInTheDocument()
    expect(screen.getByText(/Rows that did not execute were left out: 1 Cancelled\./)).toBeInTheDocument()

    await user.click(form.getByRole('button', { name: 'Import' }))

    expect(await screen.findByText(/Imported: 1 instrument imported with 2 transactions, 0 already imported, 1 skipped\./)).toBeInTheDocument()
    const imported = within(screen.getByRole('table', { name: 'Instruments in the Groww trade export' }))
    expect(within(imported.getByRole('row', { name: /ALPHA/ })).getByText('2 transactions added; its lots match Groww.')).toBeInTheDocument()
    await waitFor(() =>
      expect(writes).toEqual([
        { key: 'POST /api/ledger/trade-files?check=true', body: [XLSX, 'workbook'] },
        { key: 'POST /api/ledger/trade-files?check=false', body: [XLSX, 'workbook'] },
      ]),
    )
  })

  it('shows why the api refused a file', async () => {
    stubApi("Groww's holdings have not been read yet, so no trade can be checked against them.")
    const user = userEvent.setup()
    renderApp('/portfolio')

    const form = within(await screen.findByRole('form', { name: 'Upload a Groww trade export' }))
    await user.upload(form.getByLabelText('Groww stocks trade export (XLSX)'), new File(['workbook'], 'trades.xlsx', { type: XLSX }))
    await user.click(form.getByRole('button', { name: 'Import' }))

    expect(await form.findByRole('alert')).toHaveTextContent("Groww's holdings have not been read yet")
  })
})
