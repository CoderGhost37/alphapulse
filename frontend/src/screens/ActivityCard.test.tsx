import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Activity, ActivitySeries, SectorActivity } from '../api/sectors'
import { renderApp } from '../test/renderApp'

const AS_OF = '2026-11-19T10:00:00+05:30'

const CAPITAL_GOODS_SERIES: ActivitySeries = {
  id: 7,
  code: 'iip:2022-23:Use-based category:Capital Goods::index',
  name: 'IIP, Capital Goods',
  unit: 'index, 2022-23 = 100',
  frequency: 'monthly',
  year_start_month: 1,
}
const CONSTRUCTION_SERIES: ActivitySeries = {
  id: 9,
  code: 'nas:2022-23:gva:quarterly:5:constant',
  name: 'Real GVA, Construction',
  unit: '₹ crore at 2022-23 prices',
  frequency: 'quarterly',
  year_start_month: 4,
}

function term(period: string, yearAgo: string, value: string, yearAgoValue: string, growth: string) {
  return { period, year_ago: yearAgo, value, year_ago_value: yearAgoValue, growth }
}

const MEASURED: SectorActivity = {
  sector_code: 'capital_goods',
  sector_name: 'Capital goods',
  choice: { series: CAPITAL_GOODS_SERIES, reason: 'Machinery output', updated_at: AS_OF },
  suggestion: { series_code: CAPITAL_GOODS_SERIES.code, reason: 'IIP capital goods.', series: CAPITAL_GOODS_SERIES },
  status: 'measured',
  detail: null,
  latest_period: '2026-09-01',
  recent_periods: 3,
  recent_growth: '15.0748',
  trailing_growth: '13.5771',
  acceleration: '1.4977',
  terms: [
    term('2026-09-01', '2025-09-01', '123.4000000000000000', '100.0000000000000000', '23.4000'),
    term('2026-08-01', '2025-08-01', '110.0000000000000000', '100.0000000000000000', '10.0000'),
    term('2026-07-01', '2025-07-01', '111.8000000000000000', '100.0000000000000000', '11.8000'),
  ],
}
const AUTOS: SectorActivity = {
  sector_code: 'autos',
  sector_name: 'Autos and auto components',
  choice: null,
  suggestion: {
    series_code: 'iip:2022-23:Sectoral:Manufacturing:Manufacture of Motor Vehicles, Trailers and Semi-trailers:index',
    reason: 'IIP motor vehicles measures vehicle and trailer output.',
    series: { ...CAPITAL_GOODS_SERIES, id: 8, name: 'IIP, Manufacturing, Motor vehicles' },
  },
  status: 'no_series',
  detail: 'No series is chosen for this sector.',
  latest_period: null,
  recent_periods: 0,
  recent_growth: null,
  trailing_growth: null,
  acceleration: null,
  terms: [],
}
const CONSTRUCTION: SectorActivity = {
  ...AUTOS,
  sector_code: 'construction',
  sector_name: 'Construction',
  choice: { series: CONSTRUCTION_SERIES, reason: 'Construction GVA', updated_at: AS_OF },
  suggestion: null,
  status: 'not_enough_data',
  detail: 'No value for the period starting 2025-04-01, which the 12-month average needs.',
  latest_period: '2026-04-01',
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

function stubApi(sectors: SectorActivity[], write?: (request: Request) => Response | Promise<Response>) {
  const activity: Activity = { as_of: AS_OF, sectors }
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (request.method === 'GET' && url.pathname === '/api/sectors/activity') return json(activity)
    if (request.method === 'GET' && url.pathname === '/api/sectors/activity/series') {
      return json({ series: [CAPITAL_GOODS_SERIES, AUTOS.suggestion!.series, CONSTRUCTION_SERIES] })
    }
    if (request.method === 'GET' && url.pathname === '/api/sectors/runs') return json({ runs: [] })
    if (request.method === 'GET' && url.pathname === '/api/sectors/backtest') return json({ backtest: null })
    if (request.method === 'GET' && url.pathname === '/api/sectors/factor-weights') return json({ factors: [] })
    if (request.method === 'GET' && url.pathname === '/api/sectors/allocation') {
      return json({ mode: 'concentrated', top_n: 6, lambda: '0.50', sector_cap: 30, tilt_low: '0.5', tilt_high: '2' })
    }
    if (request.method === 'GET' && url.pathname === '/api/universe') {
      return json({ index_code: 'NIFTY 500', latest_import: null, cap_list: null, sectors: [], members: [] })
    }
    if (write && url.pathname.startsWith('/api/sectors/')) return write(request)
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function card() {
  const table = await screen.findByRole('table', { name: 'Activity acceleration by sector' })
  return within(table)
}

describe('Activity acceleration card', () => {
  it('shows each sector’s series, growth and acceleration, and why a sector has none', async () => {
    stubApi([MEASURED, AUTOS, CONSTRUCTION])
    renderApp('/sectors')

    const table = await card()
    const measured = within(table.getByRole('row', { name: /Capital goods/ }))
    expect(measured.getByText('IIP, Capital Goods')).toBeInTheDocument()
    expect(measured.getByText('Latest Sep 2026')).toBeInTheDocument()
    expect(measured.getByText('+15.07%')).toBeInTheDocument()
    expect(measured.getByText('+13.58%')).toBeInTheDocument()
    expect(measured.getByText('+1.50 pp')).toBeInTheDocument()

    expect(within(table.getByRole('row', { name: /Autos/ })).getByText('No series chosen')).toBeInTheDocument()
    const construction = within(table.getByRole('row', { name: /^Construction/ }))
    expect(construction.getByText(/Latest Q1 FY 2026-27\. No value for the period starting 2025-04-01/)).toBeInTheDocument()
    expect(construction.queryByRole('button', { name: /How was this calculated/ })).not.toBeInTheDocument()
  })

  it('shows every growth term and the subtraction in the calculation drawer', async () => {
    stubApi([MEASURED])
    renderApp('/sectors')

    const table = await card()
    await userEvent.click(table.getByRole('button', { name: /How was this calculated/ }))

    const drawer = await screen.findByRole('dialog')
    expect(within(drawer).getByText('Growth in Sep 2026 on Sep 2025')).toBeInTheDocument()
    expect(within(drawer).getByText('(123.40 ÷ 100.00 − 1) × 100')).toBeInTheDocument()
    expect(within(drawer).getByText('+23.40%')).toBeInTheDocument()
    expect(within(drawer).getByText('+15.07% − +13.58%')).toBeInTheDocument()
    expect(within(drawer).getAllByText('+1.50 pp').length).toBeGreaterThan(0)
  })

  it('fills a stored suggestion, saves it and shows the answer', async () => {
    const sent: unknown[] = []
    stubApi([MEASURED, AUTOS], async (request) => {
      sent.push({ method: request.method, path: new URL(request.url).pathname, body: await request.json() })
      return json({
        as_of: AS_OF,
        sectors: [MEASURED, { ...MEASURED, sector_code: 'autos', sector_name: 'Autos and auto components' }],
      })
    })
    renderApp('/sectors')
    await card()

    const form = within(screen.getByRole('form', { name: 'Choose an activity series' }))
    await userEvent.selectOptions(form.getByLabelText('Sector to measure'), 'autos')
    expect(form.getByText(/Suggested: IIP, Manufacturing, Motor vehicles\./)).toBeInTheDocument()
    await userEvent.click(form.getByRole('button', { name: 'Use suggestion' }))
    expect(form.getByLabelText('Reason')).toHaveValue('IIP motor vehicles measures vehicle and trailer output.')
    await userEvent.click(form.getByRole('button', { name: 'Save series' }))

    await waitFor(() =>
      expect(sent).toEqual([
        {
          method: 'PUT',
          path: '/api/sectors/autos/activity-series',
          body: { series_id: 8, reason: 'IIP motor vehicles measures vehicle and trailer output.' },
        },
      ]),
    )
    const table = await card()
    await waitFor(() => expect(within(table.getByRole('row', { name: /Autos/ })).getByText('+1.50 pp')).toBeInTheDocument())
    expect(form.getByLabelText('Sector to measure')).toHaveValue('')
  })

  it('removes a chosen series', async () => {
    const methods: string[] = []
    stubApi([MEASURED], (request) => {
      methods.push(`${request.method} ${new URL(request.url).pathname}`)
      return json({ as_of: AS_OF, sectors: [{ ...AUTOS, sector_code: 'capital_goods', sector_name: 'Capital goods' }] })
    })
    renderApp('/sectors')
    await card()

    const form = within(screen.getByRole('form', { name: 'Choose an activity series' }))
    await userEvent.selectOptions(form.getByLabelText('Sector to measure'), 'capital_goods')
    expect(form.getByLabelText('Reason')).toHaveValue('Machinery output')
    await userEvent.click(form.getByRole('button', { name: 'Remove series' }))

    await waitFor(() => expect(methods).toEqual(['DELETE /api/sectors/capital_goods/activity-series']))
    const table = await card()
    await waitFor(() =>
      expect(within(table.getByRole('row', { name: /Capital goods/ })).getByText('No series chosen')).toBeInTheDocument(),
    )
  })

  it('shows a refusal', async () => {
    stubApi([AUTOS], () => json({ detail: 'IIP, growth is not an activity series.' }, 422))
    renderApp('/sectors')
    await card()

    const form = within(screen.getByRole('form', { name: 'Choose an activity series' }))
    await userEvent.selectOptions(form.getByLabelText('Sector to measure'), 'autos')
    await userEvent.selectOptions(form.getByLabelText('Series'), '7')
    await userEvent.type(form.getByLabelText('Reason'), 'Try it')
    await userEvent.click(form.getByRole('button', { name: 'Save series' }))

    expect(await form.findByRole('alert')).toHaveTextContent('IIP, growth is not an activity series.')
  })

  it('shows a stale series with its values and why', async () => {
    stubApi([
      {
        ...MEASURED,
        status: 'stale',
        detail: 'The newest value is for the period starting 2026-09-01, older than 2026-10-01, so the series may have stopped.',
      },
    ])
    renderApp('/sectors')

    const row = within((await card()).getByRole('row', { name: /Capital goods/ }))
    expect(row.getByText(/Latest Sep 2026\. The newest value is for the period starting 2026-09-01/)).toBeInTheDocument()
    expect(row.getByText('+1.50 pp')).toBeInTheDocument()
  })

  it('prefills an existing choice for replacing, and clears an old refusal once a later change works', async () => {
    const sent: string[] = []
    stubApi([MEASURED], async (request) => {
      const path = new URL(request.url).pathname
      sent.push(`${request.method} ${path}`)
      if (request.method === 'PUT') return json({ detail: 'Refused once.' }, 422)
      return json({ as_of: AS_OF, sectors: [{ ...AUTOS, sector_code: 'capital_goods', sector_name: 'Capital goods' }] })
    })
    renderApp('/sectors')
    await card()

    const form = within(screen.getByRole('form', { name: 'Choose an activity series' }))
    await userEvent.selectOptions(form.getByLabelText('Sector to measure'), 'capital_goods')
    await waitFor(() => expect(form.getByLabelText('Series')).toHaveValue('7'))
    expect(form.getByLabelText('Reason')).toHaveValue('Machinery output')
    await userEvent.click(form.getByRole('button', { name: 'Replace series' }))
    expect(await form.findByRole('alert')).toHaveTextContent('Refused once.')

    await userEvent.click(form.getByRole('button', { name: 'Remove series' }))
    await waitFor(() => expect(sent).toContain('DELETE /api/sectors/capital_goods/activity-series'))
    await waitFor(() => expect(form.queryByRole('alert')).not.toBeInTheDocument())
  })
})
