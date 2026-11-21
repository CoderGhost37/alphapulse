import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type {
  Allocation,
  AllocationSettings,
  FactorValue,
  FactorWeights,
  ResearchRun,
  ResearchRunSummary,
  ResearchRunTake,
  RunFactor,
  SectorScore,
  TrendBase,
} from '../api/sectors'
import { renderApp } from '../test/renderApp'

function summary(id: number, takenAt: string, bySchedule = false): ResearchRunSummary {
  return {
    id,
    taken_at: takenAt,
    by_schedule: bySchedule,
    method: 'sector-z/1',
    factors_total: 7,
    factors_built: 2,
    factors_scored: 2,
    factors_weighted: 2,
    sectors_partial: 1,
  }
}

const FIRST = summary(1, '2026-11-01T09:30:00+05:30', true)
const SECOND = summary(2, '2026-11-19T10:00:00+05:30')

function factor(overrides: Partial<RunFactor> & Pick<RunFactor, 'factor' | 'name'>): RunFactor {
  return {
    raw_unit: 'percent',
    built: false,
    weight: '1.00',
    previous_weight: '1.00',
    status: 'not_built',
    z_kind: 'across_sectors',
    scale_rule: null,
    values_count: 0,
    ...overrides,
  }
}

const FACTORS: RunFactor[] = [
  factor({
    factor: 'macro_tailwind',
    name: 'Macro tailwind',
    raw_unit: 'strength',
    built: true,
    status: 'scored',
    scale_rule: 'mean_ad',
    values_count: 24,
  }),
  factor({
    factor: 'activity_acceleration',
    name: 'Activity acceleration',
    raw_unit: 'percentage_points',
    built: true,
    status: 'scored',
    scale_rule: 'mad',
    values_count: 6,
  }),
  factor({ factor: 'earnings_momentum', name: 'Earnings momentum' }),
  factor({ factor: 'relative_strength', name: 'Relative strength', raw_unit: 'percentage_points' }),
  factor({ factor: 'valuation', name: 'Valuation', z_kind: 'own_history' }),
  factor({ factor: 'breadth', name: 'Breadth' }),
  factor({ factor: 'foreign_flows', name: 'Foreign flows' }),
]

const CAPITAL_GOODS: SectorScore = {
  sector_code: 'capital_goods',
  sector_name: 'Capital goods',
  composite: '2.2869',
  weight_used: '2.00',
  factors_used: 2,
  partial: false,
  previous_composite: '1.7869',
  composite_change: '0.5000',
  trend_1m: { value: '-0.2500', detail: null },
  trend_3m: { value: null, detail: 'No run three months before.' },
  stage: {
    value: 'just_started',
    detail: null,
    week: '2026-11-13',
    rs_trend: '1.0653',
    rs_trend_before: '1.0360',
    rs_momentum: '0.0293',
    weeks_above: 8,
  },
  early: true,
  values: [
    {
      factor: 'macro_tailwind',
      status: 'scored',
      detail: null,
      raw: '4.000000000000',
      center: '0.000000000000',
      scale: '1.044428333333',
      z: '3.0000',
      clipped_from: '3.8298',
      contribution: '1.5000',
      previous_raw: '4.000000000000',
      previous_z: '3.0000',
      z_change: '0.0000',
      inputs: {
        kind: 'macro_tailwind',
        terms: [{ theme_id: 1, title: 'Capex cycle', counted_strength: '2', exposure: 2, contribution: '4' }],
      },
    },
    {
      factor: 'activity_acceleration',
      status: 'scored',
      detail: null,
      raw: '6.000000000000',
      center: '0.750000000000',
      scale: '3.335850000000',
      z: '1.5738',
      clipped_from: null,
      contribution: '0.7869',
      previous_raw: '3.000000000000',
      previous_z: '0.5738',
      z_change: '1.0000',
      inputs: {
        kind: 'activity_acceleration',
        activity_status: 'measured',
        series: {
          id: 7,
          code: 'iip:2022-23:Use-based category:Capital Goods::index',
          name: 'IIP, Capital Goods',
          unit: 'index',
          frequency: 'monthly',
          year_start_month: 1,
        },
        latest_period: '2026-09-01',
        recent_periods: 3,
        recent_growth: '18.0000',
        trailing_growth: '12.0000',
        terms: [
          { period: '2026-09-01', value: '118', year_ago: '2025-09-01', year_ago_value: '100', growth: '18.0000' },
        ],
      },
    },
  ],
}

const BANKS: SectorScore = {
  sector_code: 'banks',
  sector_name: 'Banks',
  composite: '0.9575',
  weight_used: '1.00',
  factors_used: 1,
  partial: true,
  previous_composite: null,
  composite_change: null,
  trend_1m: { value: null, detail: 'No composite in the earlier run.' },
  trend_3m: { value: null, detail: 'No run three months before.' },
  stage: {
    value: null,
    detail: 'Only 12 weekly RS values end on 13 Nov 2026, and a stage needs 30.',
    week: '2026-11-13',
    rs_trend: null,
    rs_trend_before: null,
    rs_momentum: null,
    weeks_above: null,
  },
  early: false,
  values: [
    { ...CAPITAL_GOODS.values[0]!, raw: '1.000000000000', z: '0.9575', clipped_from: null, contribution: '0.9575' },
    {
      ...CAPITAL_GOODS.values[1]!,
      status: 'missing',
      detail: 'No series is chosen for this sector.',
      raw: null,
      center: null,
      scale: null,
      z: null,
      contribution: null,
      inputs: {
        kind: 'activity_acceleration',
        activity_status: 'no_series',
        series: null,
        latest_period: null,
        recent_periods: 0,
        recent_growth: null,
        trailing_growth: null,
        terms: [],
      },
    },
  ],
}

const MONTH_BASE: TrendBase = { months: 1, run: { id: 9, taken_at: '2026-10-18T09:30:00+05:30' }, detail: null }
const NO_QUARTER_BASE: TrendBase = { months: 3, run: null, detail: 'No run three months before.' }

const CONCENTRATED: AllocationSettings = {
  mode: 'concentrated',
  top_n: 6,
  lambda: '0.50',
  sector_cap: 30,
  tilt_low: '0.5',
  tilt_high: '2',
}

const ALLOCATION: Allocation = {
  settings: CONCENTRATED,
  rows: [
    {
      sector_code: 'capital_goods',
      sector_name: 'Capital goods',
      composite: '2.2869',
      exp_term: '3.1386',
      benchmark_weight: null,
      weight: '30.00',
      bound: 'high',
      selected_as: 'top_n_and_early',
      detail: null,
      no_candidate: null,
    },
    {
      sector_code: 'banks',
      sector_name: 'Banks',
      composite: '0.9575',
      exp_term: '1.6131',
      benchmark_weight: null,
      weight: '30.00',
      bound: 'high',
      selected_as: 'top_n',
      detail: null,
      no_candidate: null,
    },
    {
      sector_code: 'media',
      sector_name: 'Media and entertainment',
      composite: '0.8800',
      exp_term: '1.5527',
      benchmark_weight: null,
      weight: '0.00',
      bound: null,
      selected_as: 'top_n',
      detail: 'No weight: no company in Media and entertainment can have a company score: it has 4 members, and a Z needs 5.',
      no_candidate: {
        reason: 'no_company_score',
        detail: 'no company in Media and entertainment can have a company score: it has 4 members, and a Z needs 5',
      },
    },
  ],
  unallocated: '40.00',
  detail: null,
}

const TILTED: Allocation = {
  settings: { ...CONCENTRATED, mode: 'benchmark_tilt', lambda: '1.00' },
  rows: [
    {
      sector_code: 'banks',
      sector_name: 'Banks',
      composite: null,
      exp_term: '1.0000',
      benchmark_weight: '60.0000',
      weight: '60.00',
      bound: null,
      selected_as: null,
      detail: 'No composite in this run, so its Z counts as 0.',
      no_candidate: null,
    },
    {
      sector_code: 'capital_goods',
      sector_name: 'Capital goods',
      composite: '2.2869',
      exp_term: '9.8436',
      benchmark_weight: '20.0000',
      weight: '40.00',
      bound: 'high',
      selected_as: null,
      detail: null,
      no_candidate: null,
    },
    {
      sector_code: 'media',
      sector_name: 'Media and entertainment',
      composite: '0.8800',
      exp_term: '2.4109',
      benchmark_weight: '0.0000',
      weight: '0.00',
      bound: null,
      selected_as: null,
      detail:
        'Keeps its weight, as benchmark tilt follows the index, though nothing can be shortlisted: no company in Media and entertainment passed the screen in this run (of its 4 members, 4 at liquidity).',
      no_candidate: {
        reason: 'none_passed',
        detail: 'no company in Media and entertainment passed the screen in this run (of its 4 members, 4 at liquidity)',
      },
    },
  ],
  unallocated: '0.00',
  detail: null,
}

function run(of: ResearchRunSummary, against: ResearchRunSummary | null, sectors: SectorScore[] = [BANKS, CAPITAL_GOODS]): ResearchRun {
  return {
    allocation: ALLOCATION,
    run: of,
    against,
    weights_changed: false,
    trend_base_1m: MONTH_BASE,
    trend_base_3m: NO_QUARTER_BASE,
    factors: FACTORS,
    sectors,
  }
}

const WEIGHTS: FactorWeights = {
  factors: FACTORS.map((item) => ({ factor: item.factor, name: item.name, built: item.built, weight: '1.00' })),
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

type Handler = (request: Request) => Response | Promise<Response>

function detail(runId: string, against: string | null): ResearchRun {
  if (runId === '1') return run(FIRST, null)
  if (against === '1') return run(SECOND, FIRST)
  return run(SECOND, null, [{ ...CAPITAL_GOODS, composite_change: null }])
}

function stubApi(runs: ResearchRunSummary[], writes: Record<string, Handler> = {}, details = detail) {
  const state = { runs }
  const reads: string[] = []
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    const key = `${request.method} ${url.pathname}`
    if (request.method === 'GET') reads.push(`${url.pathname}${url.search}`)
    if (key === 'GET /api/sectors/runs') return json({ runs: state.runs })
    if (key === 'GET /api/sectors/backtest') return json({ backtest: null })
    if (key === 'GET /api/sectors/factor-weights') return json(WEIGHTS)
    if (key === 'GET /api/sectors/allocation') return json(CONCENTRATED)
    const runId = /^GET \/api\/sectors\/runs\/(\d+)$/.exec(key)?.[1]
    if (runId) return json(details(runId, url.searchParams.get('against')))
    if (key === 'GET /api/sectors/activity') return json({ as_of: SECOND.taken_at, sectors: [] })
    if (key === 'GET /api/sectors/activity/series') return json({ series: [] })
    if (key === 'GET /api/universe') {
      return json({ index_code: 'NIFTY 500', latest_import: null, cap_list: null, sectors: [], members: [] })
    }
    const handler = writes[key]
    return handler ? handler(request) : new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return { state, reads }
}

async function scores() {
  return within(await screen.findByRole('table', { name: 'Sector scores' }))
}

describe('Sector scores card', () => {
  it('shows each sector’s Z per built factor and the composite, compared with the run before', async () => {
    const { reads } = stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    expect(table.getByRole('columnheader', { name: 'Macro tailwind Z' })).toBeInTheDocument()
    expect(table.getByRole('columnheader', { name: 'Activity acceleration Z' })).toBeInTheDocument()
    expect(table.queryByRole('columnheader', { name: /Earnings momentum/ })).not.toBeInTheDocument()

    const capitalGoods = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getByText('+3.00')).toBeInTheDocument()
    expect(capitalGoods.getByText('+1.57')).toBeInTheDocument()
    expect(capitalGoods.getByText('+2.29')).toBeInTheDocument()
    expect(capitalGoods.getByText('Up')).toBeInTheDocument()
    expect(capitalGoods.getByText('+0.50')).toBeInTheDocument()
    expect(capitalGoods.getByText('2 of 7 factors')).toBeInTheDocument()
    expect(capitalGoods.queryByText('Partial')).not.toBeInTheDocument()

    const banks = within(table.getByRole('row', { name: /Banks/ }))
    expect(banks.getByText('1 of 7 factors')).toBeInTheDocument()
    expect(banks.getByText('Partial')).toBeInTheDocument()
    expect(banks.getAllByText('+0.96')).toHaveLength(2)
    expect(banks.getAllByText('–', { selector: 'td' })).toHaveLength(4)

    expect(
      screen.getByText(
        'Not built yet: Earnings momentum, Relative strength, Valuation, Breadth, Foreign flows. Each joins the composite once it is built.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Run')).toHaveValue('2')
    expect(screen.getByLabelText('Compare with')).toHaveValue('1')
    expect(reads).toContain('/api/sectors/runs/2?against=1')
  })

  it('shows each sector’s 1- and 3-month trend and the runs they are measured from', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    expect(table.getByRole('columnheader', { name: '1-month trend' })).toBeInTheDocument()
    expect(table.getByRole('columnheader', { name: '3-month trend' })).toBeInTheDocument()
    const capitalGoods = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getByText('Down')).toBeInTheDocument()
    expect(capitalGoods.getByText('−0.25')).toBeInTheDocument()
    expect(capitalGoods.getAllByText('–', { selector: 'td' })).toHaveLength(1)
    expect(
      screen.getByText(
        'The 1-month trend is measured from the run of 18 Oct 2026, 09:30 IST. No 3-month trend. No run three months before.',
      ),
    ).toBeInTheDocument()
  })

  it('shows each sector’s stage, with a badge when it is early', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    expect(table.getByRole('columnheader', { name: 'Stage' })).toBeInTheDocument()
    const capitalGoods = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getByText('Just started')).toBeInTheDocument()
    expect(capitalGoods.getByText('Early')).toBeInTheDocument()
    const banks = within(table.getByRole('row', { name: /Banks/ }))
    expect(banks.queryByText('Early')).not.toBeInTheDocument()
    expect(banks.queryByText(/Started|Starting|Underway|Fading/i)).not.toBeInTheDocument()
  })

  it('explains the stage from RS trend, momentum and weeks above in the drawer', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    await userEvent.click(within(table.getByRole('row', { name: /Capital goods/ })).getByRole('button', { name: /How was this calculated/ }))
    const drawer = within(await screen.findByRole('dialog'))
    expect(
      drawer.getByText(
        'Stage: RS trend in the week to 13 Nov 2026, the sector index over the Nifty 500 divided by its mean over 26 weeks',
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('Stage: RS trend 4 weeks before')).toBeInTheDocument()
    expect(drawer.getByText('1.0360')).toBeInTheDocument()
    expect(drawer.getByText('1.0653 − 1.0360')).toBeInTheDocument()
    expect(drawer.getByText('+0.0293')).toBeInTheDocument()
    expect(drawer.getByText('Stage: weeks in a row with an RS trend above 1')).toBeInTheDocument()
    expect(drawer.getByText('8 weeks')).toBeInTheDocument()
    expect(drawer.getByText('Stage: RS trend above 1 and rising, for 8 weeks or fewer')).toBeInTheDocument()
    expect(drawer.getByText('Just started')).toBeInTheDocument()
    expect(drawer.getByText('Yes')).toBeInTheDocument()
  })

  it('says in the drawer why a sector has no stage', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    await userEvent.click(within(table.getByRole('row', { name: /Banks/ })).getByRole('button', { name: /How was this calculated/ }))
    const drawer = within(await screen.findByRole('dialog'))
    expect(drawer.getByText('Only 12 weekly RS values end on 13 Nov 2026, and a stage needs 30.')).toBeInTheDocument()
  })

  it('names the base run when its composites are not like for like', async () => {
    const unlike = 'The runs weigh different factors.'
    const sectors = [{ ...CAPITAL_GOODS, trend_1m: { value: null, detail: unlike } }]
    stubApi([SECOND, FIRST], {}, () => ({
      ...run(SECOND, FIRST, sectors),
      trend_base_1m: { ...MONTH_BASE, detail: unlike },
    }))
    renderApp('/sectors')

    const capitalGoods = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getAllByText('–', { selector: 'td' })).toHaveLength(2)
    expect(
      screen.getByText(
        'No 1-month trend against the run of 18 Oct 2026, 09:30 IST. The runs weigh different factors. No 3-month trend. No run three months before.',
      ),
    ).toBeInTheDocument()
  })

  it('retraces a composite from raw values, center, scale, weight and the inputs snapshot', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await scores()
    const row = within(table.getByRole('row', { name: /Capital goods/ }))
    await userEvent.click(row.getByRole('button', { name: /How was this calculated/ }))

    const drawer = within(await screen.findByRole('dialog'))
    expect(drawer.getByText('Capital goods: composite score')).toBeInTheDocument()
    expect(drawer.getByText('(4 − 0) ÷ 1.044428333333')).toBeInTheDocument()
    expect(drawer.getByText(/clipped at ±3 from \+3\.8298\. Center is the median across sectors; scale is 1\.253314 × the mean absolute deviation/)).toBeInTheDocument()
    expect(drawer.getByText('1 × +3.0000 ÷ 2')).toBeInTheDocument()
    expect(drawer.getByText('(6 − 0.75) ÷ 3.33585')).toBeInTheDocument()
    expect(drawer.getByText(/Activity acceleration: Z = \(raw − center\) ÷ scale\. Center/)).toBeInTheDocument()
    expect(drawer.getByText('Macro tailwind: theme “Capex cycle”, strength × exposure')).toBeInTheDocument()
    expect(drawer.getByText('Activity acceleration: series IIP, Capital Goods')).toBeInTheDocument()
    expect(drawer.getByText('+18.00% − +12.00%')).toBeInTheDocument()
    expect(drawer.getByText('+1.5000 + +0.7869')).toBeInTheDocument()
    expect(drawer.getAllByText('+2.2869').length).toBeGreaterThan(0)
  })

  it('shows both relative strength windows against the Nifty 500 in the drawer', async () => {
    const factors = FACTORS.map((item) =>
      item.factor === 'relative_strength' ? { ...item, built: true, status: 'too_few' as const, values_count: 2 } : item,
    )
    const relativeStrength: FactorValue = {
      factor: 'relative_strength',
      status: 'unscored',
      detail: 'Only 2 sectors had a value to score, and a Z across sectors needs 5.',
      raw: '42.833300000000',
      center: null,
      scale: null,
      z: null,
      clipped_from: null,
      contribution: null,
      previous_raw: null,
      previous_z: null,
      z_change: null,
      inputs: {
        kind: 'relative_strength',
        cap_list_period_end: '2026-06-30',
        windows: [
          {
            months: 6,
            start: '2026-05-19',
            end: '2026-10-19',
            benchmark_start: '2026-05-19',
            benchmark_end: '2026-10-16',
            sector_return: '50.0000',
            benchmark_return: '10.0000',
            excess: '40.0000',
            members_used: 2,
          },
          {
            months: 12,
            start: '2025-11-19',
            end: '2026-10-19',
            benchmark_start: '2025-11-19',
            benchmark_end: '2026-10-16',
            sector_return: '66.6667',
            benchmark_return: '21.0000',
            excess: '45.6667',
            members_used: 2,
          },
        ],
        members: 5,
        members_without_units: 2,
        members_without_closes: 1,
      },
    }
    const sectors = [{ ...CAPITAL_GOODS, values: [...CAPITAL_GOODS.values, relativeStrength] }]
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST, sectors), factors }))
    renderApp('/sectors')

    const row = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    await userEvent.click(row.getByRole('button', { name: /How was this calculated/ }))

    const drawer = within(await screen.findByRole('dialog'))
    expect(
      drawer.getByText(
        "Relative strength: Nifty 500 members, weighted by AMFI's average caps for the six months to 30 Jun 2026",
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('5 members; 2 without a weight, 1 without a close')).toBeInTheDocument()
    expect(
      drawer.getByText(
        "Relative strength: 6-month return from 19 May 2026 to 19 Oct 2026 over 2 members, less the Nifty 500's from its closes of 19 May 2026 and 16 Oct 2026",
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('+50.0000% − +10.0000%')).toBeInTheDocument()
    expect(drawer.getByText('+66.6667% − +21.0000%')).toBeInTheDocument()
    expect(drawer.getByText('+45.6667 pp')).toBeInTheDocument()
    expect(drawer.getByText('(+40.0000 pp + +45.6667 pp) ÷ 2')).toBeInTheDocument()
    expect(drawer.getAllByText('+42.8333 pp').length).toBeGreaterThan(0)
    expect(
      drawer.getByText('Only 2 sectors had a value to score, and a Z across sectors needs 5.'),
    ).toBeInTheDocument()
  })

  it('shows the breadth now, a month ago and its change in the drawer', async () => {
    const factors = FACTORS.map((item) =>
      item.factor === 'breadth'
        ? { ...item, raw_unit: 'percentage_points' as const, built: true, status: 'too_few' as const, values_count: 2 }
        : item,
    )
    const breadth: FactorValue = {
      factor: 'breadth',
      status: 'unscored',
      detail: 'Only 2 sectors had a value to score, and a Z across sectors needs 5.',
      raw: '62.500000000000',
      center: null,
      scale: null,
      z: null,
      clipped_from: null,
      contribution: null,
      previous_raw: null,
      previous_z: null,
      z_change: null,
      inputs: {
        kind: 'breadth',
        day: '2026-11-20',
        prior_day: '2026-10-20',
        members: 6,
        members_counted: 4,
        members_without_history: 2,
        above_now: 3,
        above_then: 1,
        level: '75.0000',
        prior: '25.0000',
        change: '50.0000',
      },
    }
    const sectors = [{ ...CAPITAL_GOODS, values: [...CAPITAL_GOODS.values, breadth] }]
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST, sectors), factors }))
    renderApp('/sectors')

    const row = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    await userEvent.click(row.getByRole('button', { name: /How was this calculated/ }))

    const drawer = within(await screen.findByRole('dialog'))
    expect(
      drawer.getByText(
        'Breadth: Nifty 500 members with a close and 200 daily closes up to it on both 20 Nov 2026 and 20 Oct 2026',
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('4 of 6 members counted')).toBeInTheDocument()
    expect(drawer.getByText('Breadth: share above their 200-day average on 20 Nov 2026')).toBeInTheDocument()
    expect(drawer.getByText('3 of 4')).toBeInTheDocument()
    expect(drawer.getByText('Breadth: share above their 200-day average on 20 Oct 2026')).toBeInTheDocument()
    expect(drawer.getByText('1 of 4')).toBeInTheDocument()
    expect(drawer.getByText('25.0000%')).toBeInTheDocument()
    expect(drawer.getByText('75.0000% − 25.0000%')).toBeInTheDocument()
    expect(drawer.getByText('(75.0000% + +50.0000 pp) ÷ 2')).toBeInTheDocument()
    expect(drawer.getAllByText('+62.5000 pp').length).toBeGreaterThan(0)
  })

  it('shows the summed annual statements behind earnings momentum and that they are interim', async () => {
    const factors = FACTORS.map((item) =>
      item.factor === 'earnings_momentum'
        ? { ...item, raw_unit: 'percent' as const, built: true, status: 'too_few' as const, values_count: 4 }
        : item,
    )
    const earnings: FactorValue = {
      factor: 'earnings_momentum',
      status: 'unscored',
      detail: 'Only 4 sectors had a value to score, and a Z across sectors needs 5.',
      raw: '12.803300000000',
      center: null,
      scale: null,
      z: null,
      clipped_from: null,
      contribution: null,
      previous_raw: null,
      previous_z: null,
      z_change: null,
      inputs: {
        kind: 'earnings_momentum',
        method: 'annual/1',
        members: 3,
        members_counted: 2,
        members_stale: 1,
        members_without_statements: 0,
        standalone_used: 1,
        latest_years: [
          { month: '2026-03-01', companies: 1 },
          { month: '2025-12-01', companies: 1 },
        ],
        revenue_now: '1130.000000000000000000000000',
        revenue_prior: '1010.000000000000000000000000',
        net_profit_now: '116.000000000000000000000000',
        net_profit_prior: '102.000000000000000000000000',
        revenue_growth: '11.8812',
        profit_growth: '13.7255',
      },
    }
    const sectors = [{ ...CAPITAL_GOODS, values: [...CAPITAL_GOODS.values, earnings] }]
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST, sectors), factors }))
    renderApp('/sectors')

    const row = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    await userEvent.click(row.getByRole('button', { name: /How was this calculated/ }))

    const drawer = within(await screen.findByRole('dialog'))
    expect(
      drawer.getByText(
        "Earnings momentum: Annual statements (interim), not trailing twelve months. Each Nifty 500 member's latest year against the year before, consolidated where it has both years",
      ),
    ).toBeInTheDocument()
    expect(
      drawer.getByText(
        '2 of 3 members counted; 1 with a latest year over 18 months old, 0 without both years, 1 standalone',
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('Mar 2026 (1), Dec 2025 (1)')).toBeInTheDocument()
    expect(drawer.getByText('₹1,130.00 Cr ÷ ₹1,010.00 Cr − 1')).toBeInTheDocument()
    expect(drawer.getByText('+11.8812%')).toBeInTheDocument()
    expect(drawer.getByText('₹116.00 Cr ÷ ₹102.00 Cr − 1')).toBeInTheDocument()
    expect(drawer.getByText('+13.7255%')).toBeInTheDocument()
    expect(drawer.getByText('(+11.8812% + +13.7255%) ÷ 2')).toBeInTheDocument()
    expect(drawer.getAllByText('+12.8033%').length).toBeGreaterThan(0)
  })

  it("shows valuation's earnings yield against the sector's own history and that it is interim", async () => {
    const factors = FACTORS.map((item) =>
      item.factor === 'valuation'
        ? { ...item, built: true, status: 'scored' as const, scale_rule: 'per_sector' as const, values_count: 1 }
        : item,
    )
    const valuation: FactorValue = {
      factor: 'valuation',
      status: 'scored',
      detail: null,
      raw: '8.000000000000',
      center: '5.000000000000',
      scale: '1.482600000000',
      z: '2.0235',
      clipped_from: null,
      contribution: '0.6745',
      previous_raw: null,
      previous_z: null,
      z_change: null,
      inputs: {
        kind: 'valuation',
        method: 'ey-own-history/1',
        members: 6,
        members_with_units: 5,
        members_excluded: 1,
        set_size: 4,
        months: 3,
        first_month: '2026-08-31',
        last_month: '2026-10-31',
        net_profit_now: '32.000000000000000000000000',
        market_cap_now: '400.00',
        earnings_yield_now: '8.0000',
        center: '5.000000000000',
        scale: '1.482600000000',
        scale_rule: 'mad',
        series: [
          { month_end: '2026-10-31', earnings_yield: '8.0000' },
          { month_end: '2026-09-30', earnings_yield: '6.0000' },
          { month_end: '2026-08-31', earnings_yield: '4.0000' },
        ],
      },
    }
    const sectors = [{ ...CAPITAL_GOODS, values: [...CAPITAL_GOODS.values, valuation] }]
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST, sectors), factors }))
    renderApp('/sectors')

    const row = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    await userEvent.click(row.getByRole('button', { name: /How was this calculated/ }))

    const drawer = within(await screen.findByRole('dialog'))
    expect(
      drawer.getByText(
        'Valuation: Own history, 3 months (interim). The same Nifty 500 members at every month end: those with a weight, a close and a known net profit at each',
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('4 members in the set; 1 with a weight left out, 1 without a weight')).toBeInTheDocument()
    expect(drawer.getByText('₹32.00 Cr ÷ ₹400.00 Cr')).toBeInTheDocument()
    expect(drawer.getByText('Oct 2026 8.00%, Sep 2026 6.00%, Aug 2026 4.00%')).toBeInTheDocument()
    expect(drawer.getByText('Valuation: center, the median of the 2 months before Oct 2026')).toBeInTheDocument()
    expect(drawer.getByText('5.0000%')).toBeInTheDocument()
    expect(drawer.getByText('Valuation: scale, 1.4826 × the median absolute deviation of those months')).toBeInTheDocument()
    expect(
      drawer.getByText(
        /Valuation: Z = \(raw − center\) ÷ scale\. Center is the median of the sector's own months before; scale is 1\.4826 × the median absolute deviation of those months/,
      ),
    ).toBeInTheDocument()
    expect(drawer.getByText('(8 − 5) ÷ 1.4826')).toBeInTheDocument()
  })

  it("says why valuation has no Z against any sector's own history", async () => {
    const tooFew = FACTORS.map((item) =>
      item.factor === 'valuation' ? { ...item, built: true, status: 'too_few' as const, values_count: 0 } : item,
    )
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST), factors: tooFew }))
    renderApp('/sectors')

    expect(
      await screen.findByText('Valuation has no Z in this run: no sector had 24 months of its own history.'),
    ).toBeInTheDocument()
  })

  it('takes a run and shows it', async () => {
    const third = summary(3, '2026-11-20T10:00:00+05:30')
    const taken: ResearchRunTake = { outcome: 'taken', result: run(third, SECOND) }
    const { state } = stubApi([SECOND, FIRST], {
      'POST /api/sectors/runs': () => {
        state.runs = [third, SECOND, FIRST]
        return json(taken, 201)
      },
    })
    renderApp('/sectors')
    await scores()

    await userEvent.click(screen.getByRole('button', { name: 'Take a run now' }))

    expect(await screen.findByText('Took a run at 20 Nov 2026, 10:00 IST.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Run')).toHaveValue('3'))
    expect(screen.getByLabelText('Compare with')).toHaveValue('2')
  })

  it('says when nothing changed since the latest run', async () => {
    const unchanged: ResearchRunTake = { outcome: 'unchanged', result: run(SECOND, FIRST) }
    stubApi([SECOND, FIRST], { 'POST /api/sectors/runs': () => json(unchanged) })
    renderApp('/sectors')
    await scores()

    await userEvent.click(screen.getByRole('button', { name: 'Take a run now' }))

    expect(
      await screen.findByText('Nothing changed since the run of 19 Nov 2026, 10:00 IST, so no new run was taken.'),
    ).toBeInTheDocument()
    expect(screen.getByLabelText('Run')).toHaveValue('2')
  })

  it('says why a built factor has no Z in a run', async () => {
    const tooFew = FACTORS.map((item) =>
      item.factor === 'activity_acceleration' ? { ...item, status: 'too_few' as const, scale_rule: null, values_count: 2 } : item,
    )
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST), factors: tooFew }))
    renderApp('/sectors')

    expect(
      await screen.findByText(
        'Activity acceleration has no Z in this run: 2 of the sectors had a value, and a Z across sectors needs 5.',
      ),
    ).toBeInTheDocument()
  })

  it('compares with another run or with none', async () => {
    const { reads } = stubApi([SECOND, FIRST])
    renderApp('/sectors')
    await scores()

    await userEvent.selectOptions(screen.getByLabelText('Compare with'), '')

    await waitFor(() => expect(reads).toContain('/api/sectors/runs/2'))
    const row = within((await scores()).getByRole('row', { name: /Capital goods/ }))
    await waitFor(() => expect(row.queryByText('Up')).not.toBeInTheDocument())

    await userEvent.selectOptions(screen.getByLabelText('Run'), '1')
    await waitFor(() => expect(reads).toContain('/api/sectors/runs/1'))
    expect(screen.getByLabelText('Compare with')).toHaveValue('')
  })

  it('saves the weights as text and shows a refusal', async () => {
    const sent: unknown[] = []
    let refuse = false
    stubApi([SECOND, FIRST], {
      'PUT /api/sectors/factor-weights': async (request) => {
        sent.push(await request.json())
        if (refuse) return json({ detail: 'Give at least one built factor a weight above 0.' }, 422)
        return json({ factors: WEIGHTS.factors.map((item) => (item.factor === 'macro_tailwind' ? { ...item, weight: '2.50' } : item)) })
      },
    })
    renderApp('/sectors')
    const form = within(await screen.findByRole('form', { name: 'Factor weights' }))

    const tailwind = form.getByLabelText('Macro tailwind')
    await userEvent.clear(tailwind)
    await userEvent.type(tailwind, '2.5')
    expect(form.getByLabelText('Earnings momentum (not built yet)')).toHaveValue('1.00')
    await userEvent.click(form.getByRole('button', { name: 'Save weights' }))

    expect(await form.findByText('Weights saved. The next run uses them.')).toBeInTheDocument()
    expect(sent).toEqual([
      {
        weights: {
          macro_tailwind: '2.5',
          activity_acceleration: '1.00',
          earnings_momentum: '1.00',
          relative_strength: '1.00',
          valuation: '1.00',
          breadth: '1.00',
          foreign_flows: '1.00',
        },
      },
    ])
    expect(form.getByLabelText('Macro tailwind')).toHaveValue('2.50')

    refuse = true
    await userEvent.clear(form.getByLabelText('Macro tailwind'))
    await userEvent.type(form.getByLabelText('Macro tailwind'), '0')
    await userEvent.clear(form.getByLabelText('Activity acceleration'))
    await userEvent.type(form.getByLabelText('Activity acceleration'), '0')
    await userEvent.click(form.getByRole('button', { name: 'Save weights' }))

    expect(await form.findByRole('alert')).toHaveTextContent('Give at least one built factor a weight above 0.')
  })
})

describe('Sector weights card', () => {
  async function weights() {
    return within(await screen.findByRole('table', { name: 'Sector weights' }))
  }

  it('shows the selected run’s weights in concentrated mode, with why each sector is held and what is left as cash', async () => {
    stubApi([SECOND, FIRST])
    renderApp('/sectors')

    const table = await weights()
    expect(table.queryByRole('columnheader', { name: 'Nifty 500 weight' })).not.toBeInTheDocument()
    const capitalGoods = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getByText('+2.2869')).toBeInTheDocument()
    expect(capitalGoods.getByText('3.1386')).toBeInTheDocument()
    expect(capitalGoods.getByText('30.00%')).toBeInTheDocument()
    expect(capitalGoods.getByText('Top 6 and early. Held at the 30% cap')).toBeInTheDocument()
    expect(within(table.getByRole('row', { name: /Banks/ })).getByText('Top 6. Held at the 30% cap')).toBeInTheDocument()
    const media = within(table.getByRole('row', { name: /Media and entertainment/ }))
    expect(media.getByText('0.00%')).toBeInTheDocument()
    expect(media.getByText('No weight')).toBeInTheDocument()
    expect(
      media.getByText('Top 6. No company in Media and entertainment can have a company score: it has 4 members, and a Z needs 5.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Unallocated, held as cash: 40.00%')).toBeInTheDocument()
    expect(
      screen.getByText(
        'Concentrated: the top 6 sectors by composite and every early sector with a composite above 0, λ 0.5, each capped at 30%.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText(/^w = 100% × exp\(λ·z\) ÷ the sum of exp\(λ·z\) over the selected sectors/)).toBeInTheDocument()
  })

  it('shows each sector’s Nifty 500 weight and bound in benchmark tilt', async () => {
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST), allocation: TILTED }))
    renderApp('/sectors')

    const table = await weights()
    expect(table.getByRole('columnheader', { name: 'Nifty 500 weight' })).toBeInTheDocument()
    const banks = within(table.getByRole('row', { name: /Banks/ }))
    expect(banks.getAllByText('60.00%')).toHaveLength(2)
    expect(banks.getByText('No composite in this run, so its Z counts as 0.')).toBeInTheDocument()
    const capitalGoods = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(capitalGoods.getByText('20.00%')).toBeInTheDocument()
    expect(capitalGoods.getByText('Held at 2× the benchmark')).toBeInTheDocument()
    const media = within(table.getByRole('row', { name: /Media and entertainment/ }))
    expect(media.getByText('Nothing to shortlist')).toBeInTheDocument()
    expect(media.queryByText('No weight')).not.toBeInTheDocument()
    expect(media.getByText(/^Keeps its weight, as benchmark tilt follows the index, though nothing can be shortlisted/)).toBeInTheDocument()
    expect(screen.queryByText(/Unallocated/)).not.toBeInTheDocument()
    expect(screen.getByText('Benchmark tilt: every sector, λ 1, each between 0.5× and 2× its Nifty 500 weight.')).toBeInTheDocument()
  })

  it('says why a run has no weights', async () => {
    const none: Allocation = { ...TILTED, rows: [], unallocated: '100.00', detail: 'No Nifty 500 member has a weight and a close on the run’s date.' }
    stubApi([SECOND, FIRST], {}, () => ({ ...run(SECOND, FIRST), allocation: none }))
    renderApp('/sectors')

    expect(await screen.findByText('No Nifty 500 member has a weight and a close on the run’s date.')).toBeInTheDocument()
    expect(screen.queryByRole('table', { name: 'Sector weights' })).not.toBeInTheDocument()
  })

  it('saves the settings, reloads the run and shows a refusal', async () => {
    const sent: unknown[] = []
    let refuse = false
    const { reads } = stubApi([SECOND, FIRST], {
      'PUT /api/sectors/allocation': async (request) => {
        sent.push(await request.json())
        if (refuse) return json({ detail: 'N is 30. Choose a whole number of sectors from 1 to 24.' }, 422)
        return json({ ...CONCENTRATED, mode: 'benchmark_tilt', lambda: '1.00' })
      },
    })
    renderApp('/sectors')
    const form = within(await screen.findByRole('form', { name: 'Sector weight settings' }))
    await weights()
    const runReads = () => reads.filter((read) => read === '/api/sectors/runs/2?against=1').length
    const before = runReads()

    await userEvent.selectOptions(form.getByLabelText('Mode'), 'benchmark_tilt')
    await userEvent.clear(form.getByLabelText('λ (lambda)'))
    await userEvent.type(form.getByLabelText('λ (lambda)'), '1')
    await userEvent.click(form.getByRole('button', { name: 'Save settings' }))

    expect(await form.findByText('Settings saved. The weights above use them.')).toBeInTheDocument()
    expect(sent).toEqual([{ mode: 'benchmark_tilt', top_n: 6, lambda: '1', sector_cap: 30 }])
    expect(form.getByLabelText('λ (lambda)')).toHaveValue('1.00')
    expect(form.getByLabelText('Mode')).toHaveValue('benchmark_tilt')
    await waitFor(() => expect(runReads()).toBeGreaterThan(before))

    refuse = true
    await userEvent.clear(form.getByLabelText('Top N sectors'))
    await userEvent.type(form.getByLabelText('Top N sectors'), '30')
    await userEvent.click(form.getByRole('button', { name: 'Save settings' }))

    expect(await form.findByRole('alert')).toHaveTextContent('N is 30. Choose a whole number of sectors from 1 to 24.')
  })
})

describe('Rotation card', () => {
  it('draws the run selected in Sector scores', async () => {
    const starting: SectorScore = {
      ...CAPITAL_GOODS,
      early: false,
      stage: { ...CAPITAL_GOODS.stage, value: 'starting', rs_trend: '0.9800', rs_momentum: '0.0100', weeks_above: 0 },
    }
    stubApi([SECOND, FIRST], {}, (runId) => (runId === '1' ? run(FIRST, null, [starting]) : run(SECOND, FIRST)))
    renderApp('/sectors')

    const chart = await screen.findByRole('group', { name: 'Sector rotation, week to 13 Nov 2026' })
    expect(within(chart).getByRole('radio', { name: 'Capital goods, Just started, early' })).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Run'), '1')
    expect(await screen.findByRole('radio', { name: 'Capital goods, Starting' })).toBeInTheDocument()
    expect(screen.getByRole('group', { name: 'Sector rotation, week to 13 Nov 2026' })).toBeInTheDocument()
  })
})
