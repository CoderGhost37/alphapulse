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

function observations(asOf: string): ObservationSeries {
  return {
    series: INDIA_GDP,
    as_of: asOf,
    points: [
      { period_start: '2024-01-01', value: '6.5', known_from: '2026-11-17T16:19:11+05:30', revisions: 0, artifact_id: 7 },
      { period_start: '2025-01-01', value: '7.56666179284244', known_from: '2026-11-17T16:19:11+05:30', revisions: 1, artifact_id: 9 },
    ],
    artifacts: [],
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
    return Promise.resolve(new Response('not found', { status: 404 }))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function seriesRow(name: RegExp) {
  return within(screen.getByRole('row', { name }))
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

  it('says so when no series has been stored yet', async () => {
    stubApi([])
    renderApp('/market')

    expect(await screen.findByText('No macro series yet')).toBeInTheDocument()
  })
})
