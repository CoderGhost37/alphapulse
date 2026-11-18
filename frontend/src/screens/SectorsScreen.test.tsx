import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Imported, ImportRecord, Member, SectorSummary, Universe } from '../api/universe'
import { renderApp } from '../test/renderApp'

const IMPORT: ImportRecord = {
  id: 4,
  index_code: 'NIFTY 500',
  as_of: '2026-11-17',
  imported_at: '2026-11-17T16:30:00+05:30',
  members: 4,
  added: 4,
  removed: 0,
  skipped: 1,
  artifact: { id: 12, name: 'ind_nifty500list.csv', sha256: 'ab12', fetched_at: '2026-11-17T16:30:00+05:30' },
}

const HDFC: Member = {
  isin: 'INE040A01034',
  symbol: 'HDFCBANK',
  name: 'HDFC Bank Ltd.',
  sector_code: 'banks',
  basis: 'name_rule',
  reason: "Financial Services; the name contains 'Bank'",
  nse_industry: 'Financial Services',
  member_since: '2026-11-17',
  cap: { status: 'not_loaded' },
}
const BSE: Member = {
  isin: 'INE118H01025',
  symbol: 'BSE',
  name: 'BSE Ltd.',
  sector_code: 'nbfc',
  basis: 'name_rule',
  reason: 'Financial Services; no name rule matched, so NBFCs until checked',
  nse_industry: 'Financial Services',
  member_since: '2026-11-17',
  cap: { status: 'not_loaded' },
}
const BAJAJ: Member = {
  ...BSE,
  isin: 'INE296A01032',
  symbol: 'BAJFINANCE',
  name: 'Bajaj Finance Ltd.',
  basis: 'manual',
  reason: 'Set by Kushagra',
}
const TCS: Member = {
  isin: 'INE467B01029',
  symbol: 'TCS',
  name: 'Tata Consultancy Services Ltd.',
  sector_code: 'it',
  basis: 'industry',
  reason: 'NSE industry Information Technology',
  nse_industry: 'Information Technology',
  member_since: '2026-09-30',
  cap: { status: 'not_loaded' },
}

const SECTORS: [code: string, name: string, industry: string][] = [
  ['banks', 'Banks', 'Financial Services'],
  ['nbfc', 'NBFCs', 'Financial Services'],
  ['capital_markets', 'Capital markets', 'Financial Services'],
  ['it', 'Information technology', 'Information Technology'],
]

function universe(members: Member[], latest: ImportRecord | null = IMPORT): Universe {
  const sectors: SectorSummary[] = SECTORS.map(([code, name, industry]) => ({
    code,
    name,
    nse_industry: industry,
    members: members.filter((m) => m.sector_code === code).length,
    to_review: members.filter((m) => m.sector_code === code && m.basis === 'name_rule').length,
  }))
  return { index_code: 'NIFTY 500', latest_import: latest, cap_list: null, sectors, members }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

/** A fake api that serves the universe and lets a test answer each write. */
function stubApi(members: Member[], writes: Record<string, Handler> = {}, latest: ImportRecord | null = IMPORT) {
  const state = { members, latest }
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (request.method === 'GET' && url.pathname === '/api/universe') {
      return json(universe(state.members, state.latest))
    }
    const handler = writes[`${request.method} ${url.pathname}`]
    return handler ? handler(request) : new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, fetchMock }
}

function memberRow(name: RegExp) {
  return within(screen.getByRole('row', { name }))
}

function count(term: string) {
  return screen.getByText(term, { selector: 'dt' }).nextElementSibling?.textContent
}

function fileSummary() {
  return within(screen.getByText('Companies listed').closest('dl')!)
}

describe('Sectors screen', () => {
  it('lists each member with its NSE industry, sector, basis and reason, and counts what needs review', async () => {
    stubApi([HDFC, BSE, BAJAJ, TCS])
    renderApp('/sectors')

    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
    const hdfc = memberRow(/^HDFC Bank Ltd\./)
    expect(hdfc.getByText('HDFCBANK · INE040A01034')).toBeInTheDocument()
    expect(hdfc.getByRole('combobox', { name: 'Sector for HDFC Bank Ltd.' })).toHaveValue('banks')
    expect(hdfc.getByText('Needs review')).toBeInTheDocument()
    expect(hdfc.getByText("Financial Services; the name contains 'Bank'")).toBeInTheDocument()
    const tcs = memberRow(/^Tata Consultancy/)
    expect(tcs.getByText('NSE industry')).toBeInTheDocument()
    expect(tcs.getByText('30 Sep 2026')).toBeInTheDocument()
    expect(tcs.getByRole('button', { name: 'Confirm Tata Consultancy Services Ltd. in Information technology' })).toBeInTheDocument()
    const bajaj = memberRow(/^Bajaj Finance/)
    expect(bajaj.getByText('Set by hand')).toBeInTheDocument()
    expect(bajaj.queryByRole('button')).not.toBeInTheDocument()

    expect(count('Members')).toBe('4')
    expect(count('Need review')).toBe('2')
    expect(count('Set by hand')).toBe('1')
    expect(screen.getByRole('option', { name: 'NBFCs (2, 1 to review)' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Information technology (1)' })).toBeInTheDocument()
  })

  it('filters by sector, by what needs review, and by name, symbol or ISIN', async () => {
    const user = userEvent.setup()
    stubApi([HDFC, BSE, BAJAJ, TCS])
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    await user.selectOptions(screen.getByLabelText('Sector'), 'nbfc')
    expect(screen.getByText('2 of 4 members')).toBeInTheDocument()
    await user.click(screen.getByLabelText('Needs review only'))
    expect(screen.getByText('1 of 4 members')).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /^BSE Ltd\./ })).toBeInTheDocument()

    await user.click(screen.getByLabelText('Needs review only'))
    await user.selectOptions(screen.getByLabelText('Sector'), 'all')
    await user.type(screen.getByLabelText('Search'), 'ine467')
    expect(screen.getByText('1 of 4 members')).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /^Tata Consultancy/ })).toBeInTheDocument()
    await user.clear(screen.getByLabelText('Search'))
    await user.type(screen.getByLabelText('Search'), 'bajfinance')
    expect(screen.getByRole('row', { name: /^Bajaj Finance/ })).toBeInTheDocument()
  })

  it('confirms a placement with the sector shown, then drops it from the review list', async () => {
    const user = userEvent.setup()
    let release = () => {}
    const { state, fetchMock } = stubApi([HDFC, BSE, TCS], {
      [`POST /api/universe/instruments/${HDFC.isin}/sector/confirm`]: async () => {
        await new Promise<void>((resolve) => (release = resolve))
        const confirmed = { ...HDFC, basis: 'manual' as const, reason: `Confirmed by Kushagra (${HDFC.reason})` }
        state.members = [confirmed, BSE, TCS]
        return json(confirmed)
      },
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
    await user.click(screen.getByLabelText('Needs review only'))

    await user.click(screen.getByRole('button', { name: 'Confirm HDFC Bank Ltd. in Banks' }))

    const saving = screen.getByRole('button', { name: 'Saving… HDFC Bank Ltd. in Banks' })
    expect(saving).toBeDisabled()
    expect(screen.getByRole('combobox', { name: 'Sector for HDFC Bank Ltd.' })).toBeDisabled()
    release()
    expect(await screen.findByText('Confirmed HDFC Bank Ltd. in Banks.')).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('row', { name: /^HDFC Bank Ltd\./ })).not.toBeInTheDocument()
    expect(count('Need review')).toBe('1')
    const confirm = fetchMock.mock.calls.map(([request]) => request).find((r) => r.method === 'POST')!
    expect(await confirm.json()).toEqual({ sector_code: 'banks' })
  })

  it('moves a member to the sector picked, and keeps the choice when the save fails', async () => {
    const user = userEvent.setup()
    let fail = true
    const { state } = stubApi([HDFC, BSE, TCS], {
      [`PUT /api/universe/instruments/${BSE.isin}/sector`]: async (request) => {
        if (fail) return json({ detail: 'The database is busy.' }, 503)
        const { sector_code } = (await request.json()) as { sector_code: string }
        const moved = { ...BSE, sector_code, basis: 'manual' as const, reason: 'Set by Kushagra' }
        state.members = [HDFC, moved, TCS]
        return json(moved)
      },
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    await user.selectOptions(screen.getByRole('combobox', { name: 'Sector for BSE Ltd.' }), 'capital_markets')
    await user.click(screen.getByRole('button', { name: 'Save BSE Ltd. to Capital markets' }))

    expect(await memberRow(/^BSE Ltd\./).findByRole('alert')).toHaveTextContent('The database is busy.')
    expect(screen.getByRole('combobox', { name: 'Sector for BSE Ltd.' })).toHaveValue('capital_markets')

    fail = false
    await user.click(screen.getByRole('button', { name: 'Save BSE Ltd. to Capital markets' }))

    expect(await screen.findByText('Moved BSE Ltd. to Capital markets.')).toBeInTheDocument()
    const bse = memberRow(/^BSE Ltd\./)
    expect(bse.getByRole('combobox', { name: 'Sector for BSE Ltd.' })).toHaveValue('capital_markets')
    expect(bse.getByText('Set by hand')).toBeInTheDocument()
    expect(bse.queryByRole('alert')).not.toBeInTheDocument()
    expect(bse.queryByRole('button')).not.toBeInTheDocument()
  })

  it('shows why a confirmation was refused and the placement as it is now', async () => {
    const user = userEvent.setup()
    const { state } = stubApi([HDFC, BSE, TCS], {
      [`POST /api/universe/instruments/${BSE.isin}/sector/confirm`]: () => {
        state.members = [HDFC, { ...BSE, sector_code: 'capital_markets', basis: 'manual', reason: 'Set by Kushagra' }, TCS]
        return json({ detail: 'BSE Ltd. is in Capital markets now. Check it again before confirming.' }, 409)
      },
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    await user.click(screen.getByRole('button', { name: 'Confirm BSE Ltd. in NBFCs' }))

    const bse = memberRow(/^BSE Ltd\./)
    expect(await bse.findByRole('alert')).toHaveTextContent('BSE Ltd. is in Capital markets now')
    await waitFor(() => expect(bse.getByRole('combobox', { name: 'Sector for BSE Ltd.' })).toHaveValue('capital_markets'))
    expect(screen.queryByText(/^Confirmed/)).not.toBeInTheDocument()
  })

  it('uploads a dated file as raw CSV and shows what it changed and where it is kept', async () => {
    const user = userEvent.setup()
    const loaded: Imported = {
      ...IMPORT,
      id: 5,
      as_of: '2026-11-18',
      imported_at: '2026-11-18T09:15:00+05:30',
      members: 3,
      added: 0,
      removed: 1,
      skipped: 0,
      to_review: 1,
      artifact: { ...IMPORT.artifact, id: 13, name: 'nifty500-nov.csv' },
    }
    let sent: Request | undefined
    const { state } = stubApi([HDFC, BSE, TCS], {
      'POST /api/universe/imports': (request) => {
        sent = request
        state.members = [BSE, TCS]
        state.latest = loaded
        return json(loaded, 201)
      },
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
    expect(fileSummary().getByText('17 Nov 2026')).toBeInTheDocument()

    const csv = 'Company Name,Industry,Symbol,Series,ISIN Code\nBSE Ltd.,Financial Services,BSE,EQ,INE118H01025\n'
    await user.upload(screen.getByLabelText('Nifty 500 CSV'), new File([csv], 'nifty500-nov.csv', { type: 'text/csv' }))
    await user.type(screen.getByLabelText('As of'), '2026-11-18')
    await user.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByText('Loaded nifty500-nov.csv as of 18 Nov 2026. 1 placement needs review.')).toBeInTheDocument()
    const url = new URL(sent!.url)
    expect(Object.fromEntries(url.searchParams)).toEqual({ as_of: '2026-11-18', file_name: 'nifty500-nov.csv' })
    expect(sent!.headers.get('content-type')).toBe('text/csv')
    expect(await sent!.text()).toBe(csv)
    const summary = fileSummary()
    expect(summary.getByText('18 Nov 2026')).toBeInTheDocument()
    expect(summary.getByText('Left').nextElementSibling).toHaveTextContent('1')
    expect(summary.getByRole('link', { name: 'nifty500-nov.csv' })).toHaveAttribute('href', '/api/raw-artifacts/13/content')
    await waitFor(() => expect(count('Members')).toBe('2'))
  })

  it('shows why an upload was refused', async () => {
    const user = userEvent.setup()
    stubApi([HDFC], {
      'POST /api/universe/imports': () =>
        json({ detail: 'NIFTY 500 already has a file as of 2026-11-17; load files in date order' }, 409),
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    await user.upload(screen.getByLabelText('Nifty 500 CSV'), new File(['x'], 'old.csv', { type: 'text/csv' }))
    await user.type(screen.getByLabelText('As of'), '2026-11-01')
    await user.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('load files in date order')
  })

  it('shows an error when the upload proxy returns an empty failure response', async () => {
    const user = userEvent.setup()
    stubApi([HDFC], {
      'POST /api/universe/imports': () => new Response(null, { status: 502 }),
    })
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    await user.upload(screen.getByLabelText('Nifty 500 CSV'), new File(['x'], 'file.csv', { type: 'text/csv' }))
    await user.type(screen.getByLabelText('As of'), '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The file could not be loaded.')
    expect(screen.queryByText(/^Loaded file.csv/)).not.toBeInTheDocument()
  })

  it('rejects an oversized file before sending its body', async () => {
    const user = userEvent.setup()
    const { fetchMock } = stubApi([HDFC])
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    const file = new File([new Uint8Array(1024 * 1024 + 1)], 'large.csv', { type: 'text/csv' })
    await user.upload(screen.getByLabelText('Nifty 500 CSV'), file)
    await user.type(screen.getByLabelText('As of'), '2026-11-17')
    await user.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('larger than 1 MiB')
    expect(fetchMock.mock.calls.some(([request]) => request.method === 'POST')).toBe(false)
  })

  it('asks for the first file when no list is loaded yet, and uploads only once a file and date are chosen', async () => {
    const user = userEvent.setup()
    stubApi([], {}, null)
    renderApp('/sectors')

    expect(await screen.findByText('No constituent file loaded yet')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Upload' })
    expect(button).toBeDisabled()
    await user.upload(screen.getByLabelText('Nifty 500 CSV'), new File(['x'], 'first.csv', { type: 'text/csv' }))
    expect(button).toBeDisabled()
    await user.type(screen.getByLabelText('As of'), '2026-11-17')
    expect(button).toBeEnabled()
  })
})
