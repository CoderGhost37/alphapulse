import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ScreenName, ScreenSettings, ScreenStep, UniverseScreen } from '../api/screen'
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
    ...overrides,
  }
}

const NAMES: ScreenName[] = [
  name({ instrument_id: 1, symbol: 'BIGCAP', name: 'Big Cap Ltd', traded_value: '1234.5678' }),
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

function step(overrides: Partial<ScreenStep> & Pick<ScreenStep, 'step' | 'name'>): ScreenStep {
  return { built: true, entered: 0, dropped: 0, passed: 0, needs: null, ...overrides }
}

const STEPS: ScreenStep[] = [
  step({ step: 'nifty_500', name: "Nifty 500 on the run's date", entered: 4, passed: 4 }),
  step({ step: 'sectors', name: 'Selected sectors', entered: 4, dropped: 1, passed: 3 }),
  step({ step: 'market_cap', name: 'Market-cap bucket', entered: 3, dropped: 1, passed: 2 }),
  step({ step: 'liquidity', name: 'Liquidity', entered: 2, dropped: 1, passed: 1 }),
  step({ step: 'quality', name: 'Quality gates', built: false, entered: 1, dropped: null, passed: null, needs: 'Cash flow.' }),
  step({
    step: 'within_sector',
    name: 'Within-sector score',
    built: false,
    entered: 1,
    dropped: null,
    passed: null,
    needs: 'Metric sets.',
  }),
]

const FLOORS: ScreenSettings = { large_mid_floor: '10', small_floor: '25' }

function screened(runId: number, settings: ScreenSettings = FLOORS): UniverseScreen {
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
      },
    ],
    steps: STEPS,
    names: NAMES,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi() {
  const state = { settings: FLOORS }
  const reads: string[] = []
  const writes: unknown[] = []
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
        writes.push(body)
        state.settings = body
        return json(body)
      }
      const runId = /^GET \/api\/screen\/runs\/(\d+)$/.exec(key)?.[1]
      if (runId) return json(screened(Number(runId), state.settings))
      return new Response('not found', { status: 404 })
    }),
  )
  return { reads, writes }
}

describe('Screen', () => {
  it('shows the newest run’s funnel counts, with the steps not built yet', async () => {
    const { reads } = stubApi()
    renderApp('/screen')

    const funnel = await screen.findByRole('list', { name: 'Funnel' })
    const items = within(funnel).getAllByRole('listitem')
    expect(items.map((item) => item.textContent)).toEqual([
      "1. Nifty 500 on the run's date4 in · 0 out · 4 passed",
      '2. Selected sectors4 in · 1 out · 3 passed',
      '3. Market-cap bucket3 in · 1 out · 2 passed',
      '4. Liquidity2 in · 1 out · 1 passed',
      '5. Quality gatesNot built yetNeeds: Cash flow.',
      '6. Within-sector scoreNot built yetNeeds: Metric sets.',
    ])
    expect(reads).toContain('/api/screen/runs/2')
    expect(screen.getByText(/Market caps from AMFI’s list for the six months ended 30 Jun 2026/)).toBeInTheDocument()
    expect(screen.getByText(/Liquidity floors ₹10.00 Cr for large and mid caps and ₹25.00 Cr/)).toBeInTheDocument()
  })

  it('lists the names that passed with their traded value, and why the others dropped', async () => {
    stubApi()
    renderApp('/screen')

    const passed = within(await screen.findByRole('table', { name: 'Passed' }))
    expect(passed.getAllByRole('row')).toHaveLength(2)
    expect(passed.getByText('Big Cap Ltd')).toBeInTheDocument()
    expect(passed.getByText('₹1,234.57 Cr')).toBeInTheDocument()

    const dropped = within(screen.getByRole('table', { name: 'Dropped' }))
    expect(dropped.getAllByRole('row')).toHaveLength(4)
    const mid = dropped.getByText('Mid Cap Ltd').closest('tr')!
    expect(within(mid).getByText('4. Liquidity')).toBeInTheDocument()
    expect(within(mid).getByText('₹10.00 Cr')).toBeInTheDocument()
    expect(within(mid).getByText(/below the ₹10 crore floor for mid caps/)).toBeInTheDocument()

    const sectors = within(screen.getByRole('table', { name: 'Sectors' }))
    const power = sectors.getByText('Power').closest('tr')!
    expect(within(power).getByText(/outside the top 6/)).toBeInTheDocument()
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
    expect(within(card).getByText('1 of 3')).toBeInTheDocument()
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

  it('saves the liquidity floors as text and screens the run again under them', async () => {
    const { reads, writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/screen')
    await screen.findByRole('list', { name: 'Funnel' })
    const form = screen.getByRole('form', { name: 'Liquidity floors' })

    const largeMid = within(form).getByLabelText('Large and mid caps, ₹ crore')
    await user.clear(largeMid)
    await user.type(largeMid, '12')
    await user.click(within(form).getByRole('button', { name: 'Save floors' }))

    await waitFor(() => expect(writes).toEqual([{ large_mid_floor: '12', small_floor: '25' }]))
    expect(await screen.findByText('Floors saved. The screen above uses them.')).toBeInTheDocument()
    await waitFor(() => expect(reads.filter((path) => path === '/api/screen/runs/2')).toHaveLength(2))
    expect(await screen.findByText(/Liquidity floors ₹12.00 Cr/)).toBeInTheDocument()
  })
})
