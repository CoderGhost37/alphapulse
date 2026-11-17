import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { MacroSeries, ObservationSeries } from '../api/macro'
import { renderApp } from '../test/renderApp'

const INDIA_GDP: MacroSeries = {
  id: 1,
  source: 'world_bank',
  code: 'NY.GDP.MKTP.KD.ZG:IND',
  name: 'Real GDP growth',
  unit: '% a year',
  frequency: 'annual',
  year_start_month: 1,
  geography: 'IND',
  periods: 65,
  latest: { period_start: '2025-01-01', value: '7.56666179284244', known_from: '2026-11-17T16:19:11+05:30' },
}

const IIP: MacroSeries = {
  id: 2,
  source: 'mospi',
  code: 'iip:2022-23:General:General::index',
  name: 'IIP, general index',
  unit: 'index, 2022-23 = 100',
  frequency: 'monthly',
  year_start_month: 1,
  geography: 'IND',
  periods: 33,
  latest: { period_start: '2026-09-01', value: '124.3', known_from: '2026-11-17T19:00:02+05:30' },
}

const EMPTY: MacroSeries = { ...INDIA_GDP, id: 3, code: 'NY.GDP.MKTP.KD.ZG:CHN', geography: 'CHN', periods: 0, latest: null }

const MANUFACTURING_GVA: MacroSeries = {
  id: 4,
  source: 'mospi',
  code: 'nas:2022-23:gva:quarterly:3:constant',
  name: 'Real GVA, Manufacturing',
  unit: '₹ crore at 2022-23 prices',
  frequency: 'quarterly',
  year_start_month: 4,
  geography: 'IND',
  periods: 17,
  latest: { period_start: '2026-04-01', value: '1024417', known_from: '2026-11-18T19:45:03+05:30' },
}

const GVA_OBSERVATIONS: ObservationSeries = {
  series: MANUFACTURING_GVA,
  as_of: '2026-11-18T20:00:00+05:30',
  points: [
    { period_start: '2025-10-01', value: '1030560', known_from: '2026-11-18T19:45:03+05:30', revisions: 0, artifact_id: 11 },
    { period_start: '2026-01-01', value: '1347502', known_from: '2026-11-18T19:45:03+05:30', revisions: 0, artifact_id: 11 },
    { period_start: '2026-04-01', value: '1024417', known_from: '2026-11-18T19:45:03+05:30', revisions: 0, artifact_id: 11 },
  ],
  artifacts: [],
  edition: null,
}

const GOLD: MacroSeries = {
  id: 5,
  source: 'world_bank',
  code: 'pink:gold',
  name: 'Gold',
  unit: 'US$ a troy ounce, monthly average',
  frequency: 'monthly',
  year_start_month: 1,
  geography: 'WLD',
  periods: 322,
  latest: { period_start: '2026-10-01', value: '4105', known_from: '2026-11-18T08:00:02+05:30' },
}

const CREDIT = [
  'The World Bank: Commodity Prices - History and Projections: Bloomberg Finance L.P.; Kitco.com; World Bank.',
  'The World Bank data catalogue lists this dataset under Creative Commons Attribution 4.0 (CC BY 4.0): https://datacatalog.worldbank.org/search/dataset/0038238/commodity-prices-history-and-projections',
  'AlphaPulse keeps selected series from January 2000 and rounds each value to 15 significant digits.',
].join('\n')

const GOLD_OBSERVATIONS: ObservationSeries = {
  series: GOLD,
  as_of: '2026-11-18T10:00:00+05:30',
  points: [
    { period_start: '2026-09-01', value: '4319', known_from: '2026-11-18T08:00:02+05:30', revisions: 0, artifact_id: 12 },
    { period_start: '2026-10-01', value: '4105', known_from: '2026-11-18T08:00:02+05:30', revisions: 0, artifact_id: 12 },
  ],
  artifacts: [],
  edition: {
    published_on: '2026-11-03',
    known_from: '2026-11-18T08:00:02+05:30',
    definition: 'Gold, spot average of daily rates, from June 2025; previously (UK), 99.5% fine, London afternoon fixing, average of daily rates',
    attribution: CREDIT,
    artifact: {
      id: 12,
      name: 'https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/related/CMO-Historical-Data-Monthly.xlsx',
      sha256: '3c8d9d8dbb48342fdbf24777c39a8ce8964cc2fd0958f72f6779e6e4ad99cde2',
      fetched_at: '2026-11-17T21:00:00+05:30',
    },
  },
}

function observations(asOf: string): ObservationSeries {
  return {
    series: INDIA_GDP,
    as_of: asOf,
    points: [
      { period_start: '2024-01-01', value: '6.5', known_from: '2026-11-17T16:19:11+05:30', revisions: 0, artifact_id: 7 },
      { period_start: '2025-01-01', value: '7.56666179284244', known_from: '2026-11-17T16:19:11+05:30', revisions: 1, artifact_id: 9 },
    ],
    artifacts: [],
    edition: null,
  }
}

function json(body: unknown) {
  return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })
}

function stubApi(series: MacroSeries[]) {
  const fetchMock = vi.fn((request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/macro/series') return Promise.resolve(json(series))
    if (url.pathname === '/api/macro/series/1/observations') {
      return Promise.resolve(json(observations(url.searchParams.get('as_of') ?? '2026-11-18T10:00:00+05:30')))
    }
    if (url.pathname === '/api/macro/series/4/observations') return Promise.resolve(json(GVA_OBSERVATIONS))
    if (url.pathname === '/api/macro/series/5/observations') return Promise.resolve(json(GOLD_OBSERVATIONS))
    return Promise.resolve(new Response('not found', { status: 404 }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function seriesRow(name: RegExp) {
  return within(screen.getByRole('row', { name }))
}

/** What the detail card says for one term of its source file. */
function described(term: string) {
  return screen.getByText(term, { selector: 'dt' }).nextElementSibling
}

describe('Market screen', () => {
  it('lists every series with its latest period, short value, unit and source', async () => {
    stubApi([INDIA_GDP, IIP, EMPTY])
    renderApp('/market')

    await screen.findByRole('region', { name: 'Macro series list' })
    const gdp = seriesRow(/^Real GDP growth IND World Bank 2025/)
    expect(gdp.getByText('7.57')).toBeInTheDocument()
    expect(gdp.getByText('% a year')).toBeInTheDocument()
    expect(gdp.getByText('17 Nov 2026')).toBeInTheDocument()
    expect(seriesRow(/^IIP, general index IND MOSPI Sep 2026/).getByText('124.30')).toBeInTheDocument()
    expect(seriesRow(/^Real GDP growth CHN/).getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText('3 of 3 series')).toBeInTheDocument()
  })

  it('filters by source and by words of the name, code or area', async () => {
    const user = userEvent.setup()
    stubApi([INDIA_GDP, IIP, EMPTY])
    renderApp('/market')
    await screen.findByRole('region', { name: 'Macro series list' })

    await user.selectOptions(screen.getByLabelText('Source'), 'mospi')
    expect(screen.getByText('1 of 3 series')).toBeInTheDocument()
    expect(screen.queryByRole('row', { name: /^Real GDP growth/ })).not.toBeInTheDocument()

    await user.selectOptions(screen.getByLabelText('Source'), 'all')
    await user.type(screen.getByLabelText('Search'), 'gdp chn')
    expect(screen.getByText('1 of 3 series')).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /^Real GDP growth CHN/ })).toBeInTheDocument()
  })

  it('shows every period newest first, exact values, revisions and the raw response', async () => {
    const user = userEvent.setup()
    stubApi([INDIA_GDP, IIP])
    renderApp('/market')

    await user.click(await screen.findByRole('button', { name: 'Show Real GDP growth, IND' }))

    const table = await screen.findByRole('region', { name: 'Observations of Real GDP growth, IND' })
    expect(screen.getByRole('img', { name: 'Real GDP growth, IND, 2024 to 2025, % a year' })).toBeInTheDocument()
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((row) => row.firstChild?.textContent)).toEqual(['2025', '2024'])
    const latest = within(rows[0]!)
    expect(latest.getByText('7.56666179284244')).toBeInTheDocument()
    expect(latest.getByText('1')).toBeInTheDocument()
    expect(latest.getByRole('link', { name: '#9' })).toHaveAttribute('href', '/api/raw-artifacts/9/content')
  })

  it('names quarters of the financial year in the list, the chart and the table', async () => {
    const user = userEvent.setup()
    stubApi([INDIA_GDP, MANUFACTURING_GVA])
    renderApp('/market')

    await screen.findByRole('region', { name: 'Macro series list' })
    expect(seriesRow(/^Real GVA, Manufacturing IND MOSPI Q1 FY 2026-27/).getByText('1024417.00')).toBeInTheDocument()
    expect(seriesRow(/^Real GDP growth IND World Bank 2025/).getByText('7.57')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Show Real GVA, Manufacturing, IND' }))

    const table = await screen.findByRole('region', { name: 'Observations of Real GVA, Manufacturing, IND' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((row) => row.firstChild?.textContent)).toEqual(['Q1 FY 2026-27', 'Q4 FY 2025-26', 'Q3 FY 2025-26'])
    expect(within(rows[1]!).getByText('1347502')).toBeInTheDocument()
    expect(
      screen.getByRole('img', {
        name: 'Real GVA, Manufacturing, IND, Q3 FY 2025-26 to Q1 FY 2026-27, ₹ crore at 2022-23 prices',
      }),
    ).toBeInTheDocument()
  })

  it('asks for values as known at the end of the chosen IST day', async () => {
    const user = userEvent.setup()
    const fetchMock = stubApi([INDIA_GDP])
    renderApp('/market')
    await user.click(await screen.findByRole('button', { name: 'Show Real GDP growth, IND' }))
    await screen.findByRole('region', { name: 'Observations of Real GDP growth, IND' })

    await user.type(screen.getByLabelText('As known on'), '2026-11-17')

    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([request]) => new URL(request.url))
      expect(urls.some((url) => url.searchParams.get('as_of') === '2026-11-17T23:59:59+05:30')).toBe(true)
    })
    expect(await screen.findByText(/at 17 Nov 2026, 23:59 IST/)).toBeInTheDocument()
  })

  it('shows the source file the values came from: its date, when it was captured, definition and credit', async () => {
    const user = userEvent.setup()
    stubApi([INDIA_GDP, GOLD])
    renderApp('/market')

    await user.click(await screen.findByRole('button', { name: 'Show Gold, WLD' }))

    await screen.findByRole('region', { name: 'Observations of Gold, WLD' })
    expect(described('Publisher updated')).toHaveTextContent('3 Nov 2026')
    expect(described('Captured')).toHaveTextContent('18 Nov 2026, 08:00 IST')
    expect(described('Definition')).toHaveTextContent(/^Gold, spot average of daily rates, from June 2025; previously \(UK\)/)
    expect(described('Credit')?.textContent).toBe(CREDIT)
    expect(within(described('Source file') as HTMLElement).getByRole('link', { name: '#12' })).toHaveAttribute(
      'href',
      '/api/raw-artifacts/12/content',
    )
    const rows = within(screen.getByRole('region', { name: 'Observations of Gold, WLD' })).getAllByRole('row').slice(1)
    expect(rows.map((row) => row.firstChild?.textContent)).toEqual(['Oct 2026', 'Sep 2026'])
  })

  it('shows no source file for a series whose source states no publication date', async () => {
    const user = userEvent.setup()
    stubApi([INDIA_GDP])
    renderApp('/market')

    await user.click(await screen.findByRole('button', { name: 'Show Real GDP growth, IND' }))

    await screen.findByRole('region', { name: 'Observations of Real GDP growth, IND' })
    expect(screen.queryByText('Publisher updated')).not.toBeInTheDocument()
    expect(screen.queryByText('Credit')).not.toBeInTheDocument()
  })

  it('says so when no series has been stored yet', async () => {
    stubApi([])
    renderApp('/market')

    expect(await screen.findByText('No macro series yet')).toBeInTheDocument()
  })
})
