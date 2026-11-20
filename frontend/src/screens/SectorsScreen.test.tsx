import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CapImport, CapList, Imported, ImportRecord, Member, SectorSummary, Universe } from '../api/universe'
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
  on_upstox: false,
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
  on_upstox: false,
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
  on_upstox: false,
}

const SECTORS: [code: string, name: string, industry: string][] = [
  ['banks', 'Banks', 'Financial Services'],
  ['nbfc', 'NBFCs', 'Financial Services'],
  ['capital_markets', 'Capital markets', 'Financial Services'],
  ['it', 'Information technology', 'Information Technology'],
]

function universe(members: Member[], latest: ImportRecord | null = IMPORT, capList: CapList | null = null): Universe {
  const sectors: SectorSummary[] = SECTORS.map(([code, name, industry]) => ({
    code,
    name,
    nse_industry: industry,
    members: members.filter((m) => m.sector_code === code).length,
    to_review: members.filter((m) => m.sector_code === code && m.basis === 'name_rule').length,
  }))
  const onUpstox = members.filter((m) => m.on_upstox).length
  return {
    index_code: 'NIFTY 500',
    latest_import: latest,
    cap_list: capList,
    sectors,
    members,
    on_upstox: onUpstox > 0 ? onUpstox : null,
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

/** A fake api that serves the universe and lets a test answer each write. */
function stubApi(
  members: Member[],
  writes: Record<string, Handler> = {},
  latest: ImportRecord | null = IMPORT,
  capList: CapList | null = null,
) {
  const state = { members, latest, capList }
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (request.method === 'GET' && url.pathname === '/api/universe') {
      return json(universe(state.members, state.latest, state.capList))
    }
    if (request.method === 'GET' && url.pathname === '/api/sectors/activity') {
      return json({ as_of: '2026-11-17T16:30:00+05:30', sectors: [] })
    }
    if (request.method === 'GET' && url.pathname === '/api/sectors/activity/series') {
      return json({ series: [] })
    }
    if (request.method === 'GET' && url.pathname === '/api/sectors/runs') return json({ runs: [] })
    if (request.method === 'GET' && url.pathname === '/api/sectors/backtest') return json({ backtest: null })
    if (request.method === 'GET' && url.pathname === '/api/sectors/factor-weights') return json({ factors: [] })
    if (request.method === 'GET' && url.pathname === '/api/sectors/allocation') {
      return json({ mode: 'concentrated', top_n: 6, lambda: '0.50', sector_cap: 30, tilt_low: '0.5', tilt_high: '2' })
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

  it('counts the members on Upstox and flags a member Upstox does not list', async () => {
    stubApi([{ ...HDFC, on_upstox: true }, BSE, { ...TCS, on_upstox: true }])
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    expect(count('On Upstox')).toBe('2 of 3')
    expect(memberRow(/^BSE Ltd\./).getByText('Not on Upstox')).toBeInTheDocument()
    expect(memberRow(/^HDFC Bank Ltd\./).queryByText('Not on Upstox')).not.toBeInTheDocument()
  })

  it('flags no member before the first Upstox sync', async () => {
    stubApi([HDFC, BSE])
    renderApp('/sectors')
    await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

    expect(count('On Upstox')).toBe('Not synced yet')
    expect(screen.queryByText('Not on Upstox')).not.toBeInTheDocument()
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

  describe('AMFI market caps', () => {
    const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    const JUNE: CapList = {
      capture_id: 3,
      period_end: '2026-06-30',
      entries: 5427,
      captured_at: '2026-11-18T09:30:00+05:30',
      in_use: true,
      file: { id: 21, name: 'AverageMarketCapitalization30Jun2026.xlsx', sha256: '8e12', fetched_at: '2026-11-18T09:30:00+05:30' },
    }
    const DECEMBER: CapList = {
      ...JUNE,
      capture_id: 4,
      period_end: '2025-12-31',
      entries: 5372,
      captured_at: '2026-11-18T09:40:00+05:30',
      in_use: false,
      file: { ...JUNE.file, id: 22, name: 'AverageMarketCapitalization31Dec2025.xlsx' },
    }
    const COUNTS = { members: 4, large: 2, mid: 1, small: 0, not_in_list: 1 }
    const listed: Member[] = [
      { ...HDFC, cap: { status: 'listed', category: 'large', rank: 2, average_crore: '1286453.2326860451' } },
      { ...BSE, cap: { status: 'listed', category: 'mid', rank: 140, average_crore: '87321.5' } },
      { ...BAJAJ, cap: { status: 'not_in_list' } },
      { ...TCS, cap: { status: 'listed', category: 'large', rank: 5, average_crore: '1103224.0008' } },
    ]

    function amfiCard() {
      return within(screen.getByText('AMFI market-cap list').closest('section')!)
    }

    function sentTo(fetchMock: ReturnType<typeof vi.fn>, method: string, path: string): Request[] {
      return fetchMock.mock.calls
        .map(([request]) => request as Request)
        .filter((request) => request.method === method && new URL(request.url).pathname === path)
    }

    it('shows each member as listed with category, rank and average, or not in the list, and filters by market cap', async () => {
      const user = userEvent.setup()
      stubApi(listed, { 'GET /api/universe/cap-lists': () => json([JUNE]) }, IMPORT, JUNE)
      renderApp('/sectors')
      await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

      const hdfc = memberRow(/^HDFC Bank Ltd\./)
      expect(hdfc.getByText('Large cap')).toBeInTheDocument()
      expect(hdfc.getByText('Rank 2 · ₹12,86,453.23 Cr')).toBeInTheDocument()
      expect(hdfc.getByTitle("AMFI's six-month average: 1286453.2326860451 crore")).toBeInTheDocument()
      expect(memberRow(/^Bajaj Finance/).getByText('Not in AMFI list')).toBeInTheDocument()
      expect(screen.getByText(/Market caps from AMFI's list for the six months ended 30 Jun 2026\./)).toBeInTheDocument()
      const filter = screen.getByLabelText('Market cap')
      expect(within(filter).getAllByRole('option').map((option) => option.textContent)).toEqual([
        'All market caps',
        'Large cap (2)',
        'Mid cap (1)',
        'Small cap (0)',
        'Not in AMFI list (1)',
      ])

      await user.selectOptions(filter, 'not_in_list')
      expect(screen.getByText('1 of 4 members')).toBeInTheDocument()
      expect(screen.getByRole('row', { name: /^Bajaj Finance/ })).toBeInTheDocument()
      await user.selectOptions(filter, 'large')
      expect(screen.getByText('2 of 4 members')).toBeInTheDocument()
      await user.selectOptions(screen.getByLabelText('Sector'), 'banks')
      expect(screen.getByText('1 of 4 members')).toBeInTheDocument()
    })

    it('says Not loaded for every member before any list, without a filter or a list request', async () => {
      const { fetchMock } = stubApi([HDFC, BSE, TCS])
      renderApp('/sectors')
      await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })

      expect(memberRow(/^HDFC Bank Ltd\./).getByText('Not loaded')).toBeInTheDocument()
      expect(screen.getAllByText('Not loaded')).toHaveLength(3)
      expect(screen.queryByLabelText('Market cap')).not.toBeInTheDocument()
      expect(screen.getByText(/No AMFI market-cap list is loaded yet\./)).toBeInTheDocument()
      expect(sentTo(fetchMock, 'GET', '/api/universe/cap-lists')).toHaveLength(0)
    })

    it('uploads the XLSX as raw bytes with its type when the browser gives none, and shows the list in use', async () => {
      const user = userEvent.setup()
      const loaded: CapImport = { outcome: 'in_use', uploaded: JUNE, in_use: JUNE, members: COUNTS }
      const bytes = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 1, 2, 3])
      const { state, fetchMock } = stubApi([HDFC, BSE, BAJAJ, TCS], {
        'POST /api/universe/cap-lists': () => {
          state.members = listed
          state.capList = JUNE
          return json(loaded, 201)
        },
        'GET /api/universe/cap-lists': () => json([JUNE]),
      })
      renderApp('/sectors')
      await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
      const card = amfiCard()
      expect(card.queryByLabelText(/as of/i)).not.toBeInTheDocument()

      const file = new File([bytes], 'AverageMarketCapitalization30Jun2026.xlsx')
      expect(file.type).toBe('')
      await user.upload(card.getByLabelText('AMFI XLSX'), file)
      await user.click(card.getByRole('button', { name: 'Upload AMFI list' }))

      expect(
        await card.findByText(
          "Loaded AverageMarketCapitalization30Jun2026.xlsx. AMFI's list for the six months ended 30 Jun 2026 is now in use.",
        ),
      ).toHaveAttribute('role', 'status')
      const [sent] = sentTo(fetchMock, 'POST', '/api/universe/cap-lists')
      expect(Object.fromEntries(new URL(sent!.url).searchParams)).toEqual({
        file_name: 'AverageMarketCapitalization30Jun2026.xlsx',
      })
      expect(sent!.headers.get('content-type')).toBe(XLSX)
      expect(new Uint8Array(await sent!.arrayBuffer())).toEqual(bytes)

      const summary = within(await screen.findByLabelText('AMFI list in use'))
      expect(summary.getByText('30 Jun 2026')).toBeInTheDocument()
      expect(summary.getByText('5427')).toBeInTheDocument()
      expect(summary.getByText('18 Nov 2026, 09:30 IST')).toBeInTheDocument()
      expect(summary.getByText('2 large · 1 mid · 0 small · 1 not in the list')).toBeInTheDocument()
      expect(summary.getByRole('link', { name: 'Download as uploaded (unchanged file)' })).toHaveAttribute(
        'href',
        '/api/raw-artifacts/21/content',
      )
      const history = within(await screen.findByRole('region', { name: 'AMFI lists loaded' }))
      expect(history.getByText('In use')).toBeInTheDocument()
      const [listRequest] = sentTo(fetchMock, 'GET', '/api/universe/cap-lists')
      expect(new URL(listRequest!.url).searchParams.get('limit')).toBe('20')
      await waitFor(() => expect(memberRow(/^HDFC Bank Ltd\./).getByText('Large cap')).toBeInTheDocument())
    })

    it('says when an upload is kept as history or changed nothing', async () => {
      const user = userEvent.setup()
      const answers: CapImport[] = [
        { outcome: 'history', uploaded: DECEMBER, in_use: JUNE, members: COUNTS },
        { outcome: 'unchanged', uploaded: DECEMBER, in_use: JUNE, members: COUNTS },
      ]
      stubApi(
        listed,
        {
          'POST /api/universe/cap-lists': () => json(answers.shift(), answers.length === 1 ? 201 : 200),
          'GET /api/universe/cap-lists': () => json([DECEMBER, JUNE]),
        },
        IMPORT,
        JUNE,
      )
      renderApp('/sectors')
      await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
      const card = amfiCard()
      const file = new File([new Uint8Array([0x50, 0x4b, 3, 4])], 'AverageMarketCapitalization31Dec2025.xlsx')

      await user.upload(card.getByLabelText('AMFI XLSX'), file)
      await user.click(card.getByRole('button', { name: 'Upload AMFI list' }))
      expect(
        await card.findByText(
          'Kept AverageMarketCapitalization31Dec2025.xlsx as history. It covers the six months ended 31 Dec 2025, and the list for the six months ended 30 Jun 2026 stays in use.',
        ),
      ).toBeInTheDocument()

      await user.click(card.getByRole('button', { name: 'Upload AMFI list' }))
      expect(
        await card.findByText('This file is already the latest list for the six months ended 31 Dec 2025. Nothing changed.'),
      ).toBeInTheDocument()
      const history = within(screen.getByRole('region', { name: 'AMFI lists loaded' }))
      expect(history.getByText('History')).toBeInTheDocument()
      expect(history.getAllByRole('link', { name: /^Download as uploaded \(unchanged file\)/ })).toHaveLength(2)
    })

    it('refuses a file over 4 MiB before sending it, and shows why the api refused one', async () => {
      const user = userEvent.setup()
      const { fetchMock } = stubApi(listed, {
        'POST /api/universe/cap-lists': () => json({ detail: 'FINAL J5 holds a formula with no cached result' }, 422),
        'GET /api/universe/cap-lists': () => json([JUNE]),
      }, IMPORT, JUNE)
      renderApp('/sectors')
      await screen.findByRole('region', { name: 'Nifty 500 members and their sectors' })
      const card = amfiCard()

      await user.upload(card.getByLabelText('AMFI XLSX'), new File([new Uint8Array(4 * 1024 * 1024 + 1)], 'big.xlsx'))
      await user.click(card.getByRole('button', { name: 'Upload AMFI list' }))
      expect(await card.findByRole('alert')).toHaveTextContent('larger than 4 MiB')
      expect(sentTo(fetchMock, 'POST', '/api/universe/cap-lists')).toHaveLength(0)

      await user.upload(card.getByLabelText('AMFI XLSX'), new File([new Uint8Array([0x50, 0x4b])], 'list.xlsx'))
      await user.click(card.getByRole('button', { name: 'Upload AMFI list' }))
      await waitFor(() => expect(card.getByRole('alert')).toHaveTextContent('FINAL J5 holds a formula with no cached result'))
    })
  })
})

describe('Sectors screen order', () => {
  it('places the backtest right after the sector weights it tests', async () => {
    stubApi([HDFC])
    renderApp('/sectors')

    await screen.findByText('No backtest yet')
    const titles = screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)
    expect(titles.indexOf('Backtest')).toBe(titles.indexOf('Sector weights') + 1)
  })
})
