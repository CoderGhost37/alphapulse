import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createQueryClient } from '../api/queryClient'
import type { SectorCompanies, SetMetric } from '../api/sectors'
import type { SectorSummary } from '../api/universe'
import { CompaniesCard } from './CompaniesCard'

const SECTORS: SectorSummary[] = [
  { code: 'banks', name: 'Banks', nse_industry: 'Financial Services', members: 2, to_review: 0 },
  { code: 'it', name: 'Information technology', nse_industry: 'Information Technology', members: 2, to_review: 0 },
]

function metric(overrides: Partial<SetMetric> & Pick<SetMetric, 'id' | 'label'>): SetMetric {
  return {
    tier: 'A',
    weight: '2',
    min_years: 1,
    source: 'Plan L4 Tier A',
    unit: 'percent',
    direction: 'higher',
    formula: 'operating profit Y / revenue Y',
    stand_in: null,
    not_available: null,
    with_value: 2,
    z_status: 'scored',
    center: '20',
    scale: '5',
    ...overrides,
  }
}

const IT: SectorCompanies = {
  sector_code: 'it',
  sector_name: 'Information technology',
  as_of: '2026-11-20T10:00:00+05:30',
  set_file: 'it.yaml',
  metrics: [
    metric({ id: 'operating_margin', label: 'Operating margin', stand_in: 'EBITDA margin: no depreciation is sent' }),
    metric({
      id: 'liabilities_to_equity',
      label: 'Liabilities to equity',
      unit: 'ratio',
      direction: 'lower',
      weight: '0.5',
      formula: 'total liabilities Y / total equity Y',
    }),
    metric({ id: 'eps_cagr_3y', label: 'EPS growth, 3-year CAGR', formula: '(diluted EPS Y / diluted EPS Y-3)^(1/3) - 1' }),
    metric({
      id: 'promoter_change_4q',
      label: 'Promoter holding change, 4 quarters',
      unit: 'percentage_points',
      with_value: 0,
      z_status: 'too_few',
      center: null,
      scale: null,
    }),
    metric({
      id: 'ebit_margin',
      label: 'EBIT margin',
      tier: 'B',
      unit: null,
      direction: null,
      formula: null,
      not_available: 'not available yet: needs document extraction',
      with_value: 0,
      z_status: null,
      center: null,
      scale: null,
    }),
  ],
  companies: [
    {
      isin: 'INE467B01029',
      symbol: 'TCS',
      name: 'Tata Consultancy Services Ltd.',
      composite: '1.2500',
      partial: false,
      metrics_used: 2,
      rank: 1,
      metrics: {
        operating_margin: { raw: '24.1273', z: '1.9907', reason: null, note: null },
        liabilities_to_equity: { raw: '0.6812', z: '-0.5837', reason: null, note: null },
        eps_cagr_3y: { raw: '12.5000', z: '0.4000', reason: null, note: 'Adjusted for 1:1 bonus, ex-date 26 Nov 2025' },
        promoter_change_4q: { raw: null, z: null, reason: 'no shareholding pattern 12 months before Sep 2026', note: null },
      },
    },
    {
      isin: 'INE000N01010',
      symbol: 'NEWCO',
      name: 'New Co Ltd.',
      composite: '-0.4000',
      partial: true,
      metrics_used: 1,
      rank: 2,
      metrics: {
        operating_margin: { raw: null, z: null, reason: 'no operating profit for Mar 2026', note: null },
        liabilities_to_equity: { raw: '1.5000', z: '-0.4000', reason: null, note: null },
        eps_cagr_3y: {
          raw: null,
          z: null,
          reason: 'implied shares rise 2.19 times from Mar 2024 to Mar 2025',
          note: null,
        },
        promoter_change_4q: { raw: '-1.2500', z: null, reason: '1 companies have a value, and a Z needs 5', note: null },
      },
    },
  ],
}

function stubApi() {
  const fetchMock = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/sectors/it/companies') {
      return new Response(JSON.stringify(IT), { headers: { 'content-type': 'application/json' } })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderCard() {
  render(
    <MemoryRouter>
      <QueryClientProvider client={createQueryClient()}>
        <CompaniesCard sectors={SECTORS} />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe('Companies card', () => {
  it('asks for nothing until a sector is chosen', () => {
    const fetchMock = stubApi()
    renderCard()

    expect(screen.getByRole('heading', { name: 'Companies within a sector' })).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('ranks the chosen sector’s companies with each metric’s value in its unit', async () => {
    const user = userEvent.setup()
    stubApi()
    renderCard()

    await user.selectOptions(screen.getByLabelText('Compare the companies in'), 'it')

    const table = await screen.findByRole('region', { name: 'Ranked companies in Information technology' })
    expect(screen.getByRole('heading', { name: 'Companies in Information technology' })).toBeInTheDocument()
    const headers = within(table)
      .getAllByRole('columnheader')
      .map((cell) => cell.textContent)
    expect(headers).toEqual([
      'Rank',
      'Company',
      'Composite',
      'Operating margin *',
      'Liabilities to equity (×)',
      'EPS growth, 3-year CAGR',
      'Promoter holding change, 4 quarters',
    ])
    const tcs = within(within(table).getByRole('row', { name: /Tata Consultancy/ }))
    expect(tcs.getByRole('link', { name: 'Tata Consultancy Services Ltd.' })).toHaveAttribute(
      'href',
      '/dossier/INE467B01029',
    )
    expect(tcs.getByText('+1.25')).toBeInTheDocument()
    expect(tcs.getByText('24.13%')).toBeInTheDocument()
    expect(tcs.getByText('Z +1.99')).toBeInTheDocument()
    expect(tcs.getByText('0.68')).toBeInTheDocument()
    const newco = within(within(table).getByRole('row', { name: /New Co/ }))
    expect(newco.getByText('Partial')).toBeInTheDocument()
    expect(newco.getByText(', no operating profit for Mar 2026')).toBeInTheDocument()
    expect(newco.getByText('−1.25 pp')).toBeInTheDocument()
    expect(newco.getByText('No Z')).toBeInTheDocument()
  })

  it('says which bonus or split a value’s EPS was adjusted for', async () => {
    const user = userEvent.setup()
    stubApi()
    renderCard()

    await user.selectOptions(screen.getByLabelText('Compare the companies in'), 'it')

    const table = await screen.findByRole('region', { name: 'Ranked companies in Information technology' })
    const tcs = within(within(table).getByRole('row', { name: /Tata Consultancy/ }))
    expect(tcs.getByText('Adjusted')).toBeInTheDocument()
    expect(tcs.getByText(', Adjusted for 1:1 bonus, ex-date 26 Nov 2025')).toBeInTheDocument()
    const adjusted = within(screen.getByRole('list', { name: 'EPS adjusted for bonuses and splits' }))
    expect(adjusted.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'TCS: Adjusted for 1:1 bonus, ex-date 26 Nov 2025.',
    ])
  })

  it('marks stand-ins, says why a metric has no Z and lists Tier B KPIs as not available yet', async () => {
    const user = userEvent.setup()
    stubApi()
    renderCard()

    await user.selectOptions(screen.getByLabelText('Compare the companies in'), 'it')

    const list = within(await screen.findByRole('list', { name: 'Metrics in this set' }))
    const margin = within(list.getByText('Operating margin').closest('li')!)
    expect(margin.getByText('Stand-in')).toBeInTheDocument()
    expect(margin.getByText(/Stands in for EBITDA margin: no depreciation is sent\./)).toBeInTheDocument()
    expect(list.getByText(/Weight 0\.5, lower is better/)).toBeInTheDocument()
    expect(list.getByText(/No Z: 0 companies have a value, and a Z needs 5\./)).toBeInTheDocument()
    expect(screen.getByText('Not available yet, since they need document extraction: EBIT margin.')).toBeInTheDocument()
  })
})
