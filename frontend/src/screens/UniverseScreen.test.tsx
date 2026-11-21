import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type {
  AuditorConcern,
  GateCheck,
  ScreenName,
  ScreenSettings,
  ScreenStep,
  UniverseScreen,
} from '../api/screen'
import type { ResearchRunSummary } from '../api/sectors'
import { renderApp } from '../test/renderApp'

function summary(id: number, takenAt: string): ResearchRunSummary {
  return {
    id,
    taken_at: takenAt,
    by_schedule: false,
    method: 'sector-z/1',
    factors_total: 7,
    factors_built: 5,
    factors_scored: 5,
    factors_weighted: 5,
    sectors_partial: 0,
  }
}

const NEWER = summary(2, '2026-11-20T03:43:00+05:30')
const OLDER = summary(1, '2026-11-01T09:30:00+05:30')

const PASSED_GATES: GateCheck[] = [
  { gate: 'negative_ocf', outcome: 'passed', detail: 'Operating cash flow negative in 0 of its last 4 stored years.' },
  {
    gate: 'leverage',
    outcome: 'not_judged',
    detail: 'Total liabilities to equity not judged: no total liabilities for Mar 2026.',
  },
  { gate: 'auditor_concern', outcome: 'passed', detail: 'No auditor concern set.' },
]

function name(overrides: Partial<ScreenName> & Pick<ScreenName, 'instrument_id' | 'symbol' | 'name'>): ScreenName {
  return {
    isin: `INE${String(overrides.instrument_id).padStart(8, '0')}0`,
    sector_code: 'capital_goods',
    sector_name: 'Capital goods',
    bucket: 'large',
    amfi_rank: 5,
    traded_value: '49.5',
    sessions: 20,
    last_session: '2026-11-19',
    dropped_at: null,
    reason: null,
    gates: [],
    composite: null,
    partial: false,
    sector_rank: null,
    sector_ranked: null,
    candidate_state: null,
    ...overrides,
  }
}

const BIG = name({
  instrument_id: 1,
  symbol: 'BIGCAP',
  name: 'Big Cap Ltd',
  traded_value: '1234.5678',
  gates: PASSED_GATES,
  composite: '0.67449',
  sector_rank: 3,
  sector_ranked: 7,
})

const NAMES: ScreenName[] = [
  BIG,
  name({
    instrument_id: 5,
    symbol: 'BURNS',
    name: 'Burns Cash Ltd',
    gates: [
      {
        gate: 'negative_ocf',
        outcome: 'failed',
        detail: 'Operating cash flow was negative in 3 of its last 5 stored years (Mar 2024, Mar 2025, Mar 2026); the gate drops 3 or more.',
      },
    ],
    dropped_at: 'quality',
    reason: 'Operating cash flow was negative in 3 of its last 5 stored years (Mar 2024, Mar 2025, Mar 2026); the gate drops 3 or more.',
  }),
  name({
    instrument_id: 6,
    symbol: 'BELOWK',
    name: 'Below K Ltd',
    gates: PASSED_GATES,
    composite: '-1.349',
    sector_rank: 7,
    sector_ranked: 7,
    dropped_at: 'within_sector',
    reason: 'Company score -1.35, 7th of 7 in Capital goods. 5 names that passed the gates rank higher, and the screen keeps 5 per sector.',
  }),
  name({
    instrument_id: 2,
    symbol: 'MIDCAP',
    name: 'Mid Cap Ltd',
    bucket: 'mid',
    amfi_rank: 150,
    traded_value: '9.999',
    dropped_at: 'liquidity',
    reason: 'Median traded value ₹9.99 crore over the last 20 sessions is below the ₹10 crore floor for mid caps.',
  }),
  name({
    instrument_id: 3,
    symbol: 'POWERBIG',
    name: 'Power Big Ltd',
    sector_code: 'power',
    sector_name: 'Power',
    dropped_at: 'sectors',
    reason: 'Power is 7th by composite (+0.30), outside the top 6, and not early, so it has no weight.',
  }),
  name({
    instrument_id: 4,
    symbol: 'UNLISTED',
    name: 'Unlisted Ltd',
    sector_code: 'it',
    sector_name: 'Information technology',
    bucket: 'not_in_list',
    amfi_rank: null,
    dropped_at: 'market_cap',
    reason: 'Not on the AMFI list in use (six months to 30 Jun 2026), so it has no market-cap bucket.',
  }),
]

const STEPS: ScreenStep[] = [
  { step: 'nifty_500', name: "Nifty 500 on the run's date", entered: 6, dropped: 0, passed: 6 },
  { step: 'sectors', name: 'Selected sectors', entered: 6, dropped: 1, passed: 5 },
  { step: 'market_cap', name: 'Market-cap bucket', entered: 5, dropped: 1, passed: 4 },
  { step: 'liquidity', name: 'Liquidity', entered: 4, dropped: 1, passed: 3 },
  { step: 'quality', name: 'Quality gates', entered: 3, dropped: 1, passed: 2 },
  { step: 'within_sector', name: 'Top K by company score', entered: 2, dropped: 1, passed: 1 },
]

const SETTINGS: ScreenSettings = {
  large_mid_floor: '10',
  small_floor: '25',
  negative_ocf_gate: true,
  negative_ocf_years: '3',
  leverage_gate: true,
  leverage_limits: [
    { sector_code: 'it', sector_name: 'Information technology', limit: '4.0' },
    { sector_code: 'capital_goods', sector_name: 'Capital goods', limit: '4.0' },
  ],
  top_k: '5',
}

function screened(runId: number, settings: ScreenSettings, concerns: AuditorConcern[]): UniverseScreen {
  return {
    run_id: runId,
    taken_at: runId === 2 ? NEWER.taken_at : OLDER.taken_at,
    day: runId === 2 ? '2026-11-20' : '2026-11-01',
    allocation: { mode: 'concentrated', top_n: 6 },
    settings,
    cap_list: { period_end: '2026-06-30', captured_at: '2026-07-15T10:00:00+05:30' },
    sectors: [
      {
        sector_code: 'capital_goods',
        sector_name: 'Capital goods',
        composite: '1.2',
        rank: 1,
        early: false,
        held_as: 'top_n',
        weight: '30.00',
        small_caps: true,
        detail: null,
        no_candidate: null,
      },
      {
        sector_code: 'media',
        sector_name: 'Media and entertainment',
        composite: '0.9',
        rank: 3,
        early: false,
        held_as: 'top_n',
        weight: '0.00',
        small_caps: true,
        detail: null,
        no_candidate: {
          reason: 'no_company_score',
          detail: 'no company in Media and entertainment can have a company score: it has 4 members, and a Z needs 5',
        },
      },
      {
        sector_code: 'power',
        sector_name: 'Power',
        composite: '0.3',
        rank: 7,
        early: false,
        held_as: null,
        weight: null,
        small_caps: false,
        detail: 'Power is 7th by composite (+0.30), outside the top 6, and not early, so it has no weight.',
        no_candidate: null,
      },
    ],
    steps: STEPS,
    gates: [
      { gate: 'negative_ocf', name: 'Negative operating cash flow', applied: true, detail: 'Drops a company…' },
      { gate: 'leverage', name: 'Total liabilities to equity', applied: true, detail: 'Drops a company above…' },
      {
        gate: 'pledge',
        name: 'Promoter pledge',
        applied: false,
        detail: 'No data source: Upstox sends no pledge figure.',
      },
      {
        gate: 'auditor_concern',
        name: 'Auditor concern',
        applied: true,
        detail: `Drops a company with an auditor concern set by hand. ${concerns.length} set now.`,
      },
    ],
    auditor_concerns: concerns,
    names: NAMES,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi() {
  const state: { settings: ScreenSettings; concerns: AuditorConcern[]; started: string[] } = {
    settings: SETTINGS,
    concerns: [],
    started: [],
  }
  const reads: string[] = []
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (request.method === 'GET') reads.push(url.pathname)
      if (key === 'GET /api/sectors/runs') return json({ runs: [NEWER, OLDER] })
      if (key === 'GET /api/screen/settings') return json(state.settings)
      if (key === 'PUT /api/screen/settings') {
        const body = (await request.json()) as ScreenSettings
        writes.push({ key, body })
        state.settings = { ...state.settings, top_k: body.top_k, large_mid_floor: body.large_mid_floor }
        return json(state.settings)
      }
      const isin = /^(?:PUT|DELETE) \/api\/screen\/auditor-concerns\/(\w+)$/.exec(key)?.[1]
      if (isin && request.method === 'PUT') {
        const body = (await request.json()) as { reason: string }
        writes.push({ key, body })
        const concern = {
          instrument_id: 1,
          isin,
          symbol: 'BIGCAP',
          name: 'Big Cap Ltd',
          reason: body.reason,
          set_at: '2026-11-20T10:00:00+05:30',
        }
        state.concerns = [concern]
        return json(concern)
      }
      if (isin) {
        writes.push({ key, body: null })
        state.concerns = []
        return new Response(null, { status: 204 })
      }
      if (key === 'POST /api/candidates') {
        const body = (await request.json()) as { isin: string }
        writes.push({ key, body })
        state.started.push(body.isin)
        return json({})
      }
      const runId = /^GET \/api\/screen\/runs\/(\d+)$/.exec(key)?.[1]
      if (runId) {
        const found = screened(Number(runId), state.settings, state.concerns)
        const names = found.names.map((name) =>
          state.started.includes(name.isin) ? { ...name, candidate_state: 'researching' as const } : name,
        )
        return json({ ...found, names })
      }
      return new Response('not found', { status: 404 })
    }),
  )
  return { reads, writes }
}

describe('Screen', () => {
  it('shows the newest run’s counts for all six steps', async () => {
    const { reads } = stubApi()
    renderApp('/screen')

    const funnel = await screen.findByRole('list', { name: 'Funnel' })
    const items = within(funnel).getAllByRole('listitem')
    expect(items.map((item) => item.textContent)).toEqual([
      "1. Nifty 500 on the run's date6 in · 0 out · 6 passed",
      '2. Selected sectors6 in · 1 out · 5 passed',
      '3. Market-cap bucket5 in · 1 out · 4 passed',
      '4. Liquidity4 in · 1 out · 3 passed',
      '5. Quality gates3 in · 1 out · 2 passed',
      '6. Top K by company score2 in · 1 out · 1 passed',
    ])
    expect(reads).toContain('/api/screen/runs/2')
    expect(screen.getByText(/Market caps from AMFI’s list for the six months ended 30 Jun 2026/)).toBeInTheDocument()
    expect(screen.getByText(/The top 5 per sector by company score make the shortlist/)).toBeInTheDocument()
  })

  it('marks a held sector where no name can be shortlisted as having no weight, and says why', async () => {
    stubApi()
    renderApp('/screen')

    const sectors = within(await screen.findByRole('table', { name: 'Sectors' }))
    const media = within(sectors.getByRole('row', { name: /Media and entertainment/ }))
    expect(media.getByText('0.00%')).toBeInTheDocument()
    expect(media.getByText('No weight')).toBeInTheDocument()
    expect(
      media.getByText('No company in Media and entertainment can have a company score: it has 4 members, and a Z needs 5.'),
    ).toBeInTheDocument()
    expect(within(sectors.getByRole('row', { name: /Capital goods/ })).queryByText('No weight')).not.toBeInTheDocument()
  })

  it('lists the shortlist with its sector rank, company score and gate notes', async () => {
    stubApi()
    renderApp('/screen')

    const shortlist = within(await screen.findByRole('table', { name: 'Shortlist' }))
    expect(shortlist.getAllByRole('row')).toHaveLength(2)
    const big = shortlist.getByText('Big Cap Ltd').closest('tr')!
    expect(within(big).getByText('3 of 7')).toBeInTheDocument()
    expect(within(big).getByText('+0.6745')).toBeInTheDocument()
    expect(within(big).getByText('₹1,234.57 Cr')).toBeInTheDocument()
    expect(
      within(big).getByText('Total liabilities to equity not judged: no total liabilities for Mar 2026.'),
    ).toBeInTheDocument()
  })

  it('shows each gate, pledge without a source, and why names dropped at steps 5 and 6', async () => {
    stubApi()
    renderApp('/screen')

    const gates = within(await screen.findByRole('list', { name: 'Quality gates' }))
    expect(gates.getAllByRole('listitem')).toHaveLength(4)
    const pledge = gates.getByText('Promoter pledge').closest('li')!
    expect(pledge).toHaveTextContent('Not applied')
    expect(pledge).toHaveTextContent('No data source: Upstox sends no pledge figure.')

    const dropped = within(screen.getByRole('table', { name: 'Dropped' }))
    const burns = dropped.getByText('Burns Cash Ltd').closest('tr')!
    expect(within(burns).getByText('5. Quality gates')).toBeInTheDocument()
    expect(within(burns).getByText(/negative in 3 of its last 5 stored years/)).toBeInTheDocument()
    const below = dropped.getByText('Below K Ltd').closest('tr')!
    expect(within(below).getByText('6. Top K by company score')).toBeInTheDocument()
    expect(within(below).getByText(/7th of 7 in Capital goods/)).toBeInTheDocument()
    const mid = dropped.getByText('Mid Cap Ltd').closest('tr')!
    expect(within(mid).queryByRole('button')).not.toBeInTheDocument()
  })

  it('sets an auditor concern from a shortlisted row and clears it from the gates', async () => {
    const { writes, reads } = stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    await screen.findByRole('table', { name: 'Shortlist' })

    await user.click(screen.getByRole('button', { name: 'Set an auditor concern on Big Cap Ltd' }))
    const form = screen.getByRole('form', { name: 'Auditor concern on Big Cap Ltd' })
    await user.type(within(form).getByRole('textbox'), 'Qualified opinion on FY26 accounts.')
    await user.click(within(form).getByRole('button', { name: 'Set concern' }))

    await waitFor(() =>
      expect(writes).toEqual([
        {
          key: 'PUT /api/screen/auditor-concerns/INE000000010',
          body: { reason: 'Qualified opinion on FY26 accounts.' },
        },
      ]),
    )
    const concerns = within(await screen.findByRole('list', { name: 'Auditor concerns' }))
    expect(concerns.getByText('Qualified opinion on FY26 accounts.')).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'Auditor concern on Big Cap Ltd' })).not.toBeInTheDocument()
    expect(reads.filter((path) => path === '/api/screen/runs/2').length).toBeGreaterThan(1)

    await user.click(concerns.getByRole('button', { name: 'Clear the auditor concern on Big Cap Ltd' }))

    await waitFor(() => expect(writes.at(-1)).toEqual({ key: 'DELETE /api/screen/auditor-concerns/INE000000010', body: null }))
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Auditor concerns' })).not.toBeInTheDocument())
  })

  it('starts research on a shortlisted name from the run shown and then links to it', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    const shortlist = within(await screen.findByRole('table', { name: 'Shortlist' }))

    await user.click(shortlist.getByRole('button', { name: 'Start research on Big Cap Ltd' }))

    await waitFor(() =>
      expect(writes).toEqual([{ key: 'POST /api/candidates', body: { isin: 'INE000000010', run_id: 2 } }]),
    )
    const link = await shortlist.findByRole('link', { name: 'Researching' })
    expect(link).toHaveAttribute('href', '/candidates?isin=INE000000010')
  })

  it('filters the dropped names by step and by sector', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    await screen.findByRole('table', { name: 'Dropped' })
    const card = screen.getByRole('heading', { name: 'Dropped' }).closest('section')!

    await user.selectOptions(within(card).getByLabelText('Step'), '3. Market-cap bucket')
    let rows = within(screen.getByRole('table', { name: 'Dropped' })).getAllByRole('row')
    expect(rows.map((row) => row.textContent)).toEqual([expect.stringContaining('Dropped at'), expect.stringContaining('Unlisted Ltd')])

    await user.selectOptions(within(card).getByLabelText('Step'), 'All steps')
    await user.selectOptions(within(card).getByLabelText('Sector'), 'Power')
    rows = within(screen.getByRole('table', { name: 'Dropped' })).getAllByRole('row')
    expect(rows).toHaveLength(2)
    expect(rows[1]).toHaveTextContent('Power Big Ltd')
    expect(within(card).getByText('1 of 5')).toBeInTheDocument()
  })

  it('reads the run chosen in the picker', async () => {
    const { reads } = stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    await screen.findByRole('list', { name: 'Funnel' })

    await user.selectOptions(screen.getByLabelText('Run'), '1')

    await waitFor(() => expect(reads).toContain('/api/screen/runs/1'))
    expect(await screen.findByText(/Members on 1 Nov 2026/)).toBeInTheDocument()
  })

  it('saves every setting as text and screens the run again under them', async () => {
    const { reads, writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    await screen.findByRole('list', { name: 'Funnel' })
    const form = screen.getByRole('form', { name: 'Screen settings' })

    const k = within(form).getByLabelText('K, names kept per sector')
    await user.clear(k)
    await user.type(k, '3')
    const it = within(form).getByLabelText('Information technology')
    await user.clear(it)
    await user.type(it, '2.5')
    await user.click(within(form).getByLabelText('Drop names with negative cash flow'))
    await user.click(within(form).getByRole('button', { name: 'Save settings' }))

    await waitFor(() =>
      expect(writes).toEqual([
        {
          key: 'PUT /api/screen/settings',
          body: {
            large_mid_floor: '10',
            small_floor: '25',
            negative_ocf_gate: false,
            negative_ocf_years: '3',
            leverage_gate: true,
            top_k: '3',
            leverage_limits: [
              { sector_code: 'it', limit: '2.5' },
              { sector_code: 'capital_goods', limit: '4.0' },
            ],
          },
        },
      ]),
    )
    expect(await screen.findByText('Settings saved. The screen above uses them.')).toBeInTheDocument()
    await waitFor(() => expect(reads.filter((path) => path === '/api/screen/runs/2')).toHaveLength(2))
    expect(await screen.findByText(/The top 3 per sector by company score make the shortlist/)).toBeInTheDocument()
  })
})
