import { File as NodeFile } from 'node:buffer'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CasImport, CasImportRecord } from '../api/cas'
import type { Holdings } from '../api/holdings'
import { renderApp } from '../test/renderApp'

const EMPTY: Holdings = {
  as_of: '2026-12-07',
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

const GIFT = 'The row on 1 Mar 2026 is units gifted in, which arrive with no cost of their own.'

function result(checkedOnly: boolean): CasImport {
  return {
    checked_only: checkedOnly,
    import_id: checkedOnly ? null : 3,
    parser: 'cas/2; casparser 1.4.1; pypdfium2 5.15.2',
    file_type: 'CAMS',
    period_from: '2016-01-01',
    period_to: '2026-12-04',
    digest: 'abc123',
    folios: 2,
    imported: 1,
    already_imported: 0,
    blocked: 1,
    transactions_added: 24,
    transactions_on_file: 0,
    warnings: [],
    schemes: [
      {
        amc: 'Alpha Mutual Fund',
        folio: '1234567/89',
        name: 'Alpha Nifty 50 Index Fund - Direct Plan - Growth',
        isin: 'INF000A01AA1',
        amfi_code: 900001,
        verdict: 'imported',
        rows: 24,
        added: 24,
        on_file: 0,
        closing_units: '241.5',
        held_units: '241.5',
        reasons: [],
        notes: [],
      },
      {
        amc: 'Beta Mutual Fund',
        folio: '7654321',
        name: 'Beta Liquid Fund - Direct Plan - Growth',
        isin: 'INF000B01BB2',
        amfi_code: 900002,
        verdict: 'blocked',
        rows: 3,
        added: 0,
        on_file: 0,
        closing_units: '12.5',
        held_units: null,
        reasons: [GIFT],
        notes: [],
      },
    ],
  }
}

const RECORD: CasImportRecord = {
  id: 2,
  imported_at: '2026-11-30T09:00:00+05:30',
  file_type: 'CAMS',
  period_from: '2016-01-01',
  period_to: '2026-11-28',
  parser: 'cas/2; casparser 1.4.1; pypdfium2 5.15.2',
  schemes: 2,
  imported: 1,
  already_imported: 0,
  blocked: 1,
  transactions_added: 20,
  transactions_on_file: 0,
  blocked_schemes: [{ amc: 'Beta Mutual Fund', name: 'Beta Liquid Fund - Direct Plan - Growth', reasons: [GIFT] }],
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/**
 * jsdom's File and FormData are not the ones Node's Request reads a form from, so a test that
 * sends a form uses Node's own, as a browser uses its own.
 */
async function nodeForms() {
  const formData = (await new Response(new URLSearchParams('a=1')).formData()).constructor
  vi.stubGlobal('FormData', formData)
}

function statementFile(): File {
  return new NodeFile(['%PDF-1.7'], 'cas.pdf', { type: 'application/pdf' }) as unknown as File
}

function stubApi(refusal: string | null = null) {
  const sent: { check: string | null; fields: Record<string, string> }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/holdings') return json(EMPTY)
      if (key === 'GET /api/cas/imports') return json([RECORD])
      if (key === 'POST /api/cas/imports') {
        // Node's form parser makes jsdom Files it then refuses, so the parts are read as text.
        const fields: Record<string, string> = {}
        const body = await request.text()
        for (const part of body.matchAll(/name="(\w+)"(?:; filename="([^"]+)")?\r\n(?:Content-Type: [^\r]+\r\n)?\r\n([^\r]*)/g)) {
          fields[part[1]] = part[2] ? `file:${part[2]}` : part[3]
        }
        sent.push({ check: url.searchParams.get('check'), fields })
        if (refusal) return json({ detail: refusal }, 422)
        const check = url.searchParams.get('check') === 'true'
        return json(result(check), check ? 200 : 201)
      }
      return json({ detail: 'Not found' }, 404)
    }),
  )
  return sent
}

describe('CAS upload on Portfolio', () => {
  it('says how to request the statement and shows the last import with its blocked schemes', async () => {
    stubApi()
    renderApp('/portfolio')

    expect(await screen.findByText(/choose CAMS\+KFintech, Detailed \(with transactions\), the period since inception/)).toBeInTheDocument()
    const blocked = within(await screen.findByRole('list', { name: 'Schemes the last import blocked' }))
    expect(blocked.getByText(/units gifted in/)).toBeInTheDocument()
  })

  it('checks first, then imports exactly what was checked, and lists each blocked scheme with its reason', async () => {
    const sent = stubApi()
    await nodeForms()
    const user = userEvent.setup()
    const { queryClient } = renderApp('/portfolio')

    const form = within(await screen.findByRole('form', { name: 'Upload a CAS' }))
    await user.upload(form.getByLabelText('Detailed CAS (PDF)'), statementFile())
    await user.type(form.getByLabelText('Statement password'), 'Tulip-Orbit-7319')
    expect(form.getByRole('button', { name: 'Import' })).toBeDisabled()
    // Advice read before the import, as a visit to Mutual funds leaves it.
    queryClient.setQueryData(['mutual-funds', 'advice'], { holdings: [] })
    await user.click(form.getByRole('button', { name: 'Check' }))
    expect(queryClient.getQueryState(['mutual-funds', 'advice'])?.isInvalidated).toBe(false)

    expect(await screen.findByText(/Checked, nothing written: 1 scheme would be imported with 24 transactions, 0 already imported, 1 blocked\./)).toBeInTheDocument()
    const table = within(screen.getByRole('table', { name: 'Schemes in the statement' }))
    expect(within(table.getByRole('row', { name: /Beta Liquid/ })).getByText(GIFT)).toBeInTheDocument()
    expect(within(table.getByRole('row', { name: /Alpha Nifty/ })).getByText('Would import')).toBeInTheDocument()

    await user.click(form.getByRole('button', { name: 'Import' }))

    expect(await screen.findByText(/Imported: 1 scheme imported with 24 transactions/)).toBeInTheDocument()
    // Once imported, the card lets go of the statement and its password.
    expect(form.getByLabelText('Statement password')).toHaveValue('')
    expect((form.getByLabelText('Detailed CAS (PDF)') as HTMLInputElement).files).toHaveLength(0)
    expect(form.getByRole('button', { name: 'Check' })).toBeDisabled()
    await waitFor(() =>
      expect(sent).toEqual([
        { check: 'true', fields: { file: 'file:cas.pdf', password: 'Tulip-Orbit-7319' } },
        { check: 'false', fields: { file: 'file:cas.pdf', password: 'Tulip-Orbit-7319', digest: 'abc123' } },
      ]),
    )
    // A confirmed import, one that blocked a scheme included, makes the fund advice read again.
    expect(queryClient.getQueryState(['mutual-funds', 'advice'])?.isInvalidated).toBe(true)
    // The mutations the cache keeps cannot send the statement again: they hold neither it nor the password.
    const kept = queryClient.getMutationCache().getAll()
    expect(kept.length).toBeGreaterThan(0)
    for (const mutation of kept) {
      expect(JSON.stringify(mutation.state)).not.toContain('Tulip-Orbit-7319')
      await expect(mutation.options.mutationFn?.({ check: true }, undefined as never)).rejects.toThrow('Choose the statement and type its password.')
    }
    expect(sent).toHaveLength(2)
  })

  it('shows why the api refused the statement', async () => {
    stubApi('The password does not open this PDF.')
    await nodeForms()
    const user = userEvent.setup()
    renderApp('/portfolio')

    const form = within(await screen.findByRole('form', { name: 'Upload a CAS' }))
    await user.upload(form.getByLabelText('Detailed CAS (PDF)'), statementFile())
    await user.type(form.getByLabelText('Statement password'), 'wrong')
    await user.click(form.getByRole('button', { name: 'Check' }))

    expect(await form.findByRole('alert')).toHaveTextContent('The password does not open this PDF.')
  })
})
