import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { PortfolioProposal, PortfolioStock, ProposalSettings, ProposalSource } from '../api/proposal'
import { renderApp } from '../test/renderApp'

const RUNS = [
  { id: 8, taken_at: '2026-11-20T15:18:00+05:30', by_schedule: false },
  { id: 7, taken_at: '2026-11-01T09:00:00+05:30', by_schedule: true },
].map((run) => ({
  ...run,
  method: 'test',
  factors_built: 6,
  factors_scored: 6,
  factors_total: 7,
  factors_weighted: 5,
  sectors_partial: 0,
}))

const DEFAULTS: ProposalSettings = { stock_weighting: 'equal', stock_cap: 8, sector_cap: 30, mix_target: null }

function stock(symbol: string, weight: string, overrides: Partial<PortfolioStock> = {}): PortfolioStock {
  return {
    isin: `INE${symbol}01`,
    symbol,
    name: `${symbol} Ltd`,
    composite: '0.5',
    term: null,
    bucket: 'large',
    weight,
    capped: weight === '8.00',
    detail: weight === '8.00' ? 'Held at the 8% stock cap.' : null,
    ...overrides,
  }
}

function proposal(source: ProposalSource, runId: number, settings: ProposalSettings): PortfolioProposal {
  const candidates = source === 'candidates'
  return {
    run: RUNS.find((run) => run.id === runId)!,
    source,
    settings,
    allocation_mode: 'concentrated',
    sectors: [
      {
        sector_code: 'capital_goods',
        sector_name: 'Capital goods',
        run_weight: '30.00',
        weight: candidates ? '16.00' : '30.00',
        capped: false,
        stocks: candidates
          ? [stock('BEL', '8.00'), stock('HAL', '8.00')]
          : ['BEL', 'HAL', 'ABB', 'SIEMENS', 'CGPOWER'].map((symbol) => stock(symbol, '6.00')),
      },
    ],
    invested: candidates ? '16.00' : '30.00',
    unallocated: candidates ? '84.00' : '70.00',
    shortfalls: [
      { shortfall: 'run', sector_code: null, sector_name: null, weight: '40.00', detail: 'The run’s sector weights leave 40.00% unallocated.' },
      ...(candidates
        ? [
            {
              shortfall: 'stock_cap' as const,
              sector_code: 'capital_goods',
              sector_name: 'Capital goods',
              weight: '14.00',
              detail: 'Every name in Capital goods is at the 8% stock cap, so the sector places 16.00% of its 30.00%: 14.00% unallocated.',
            },
          ]
        : []),
      {
        shortfall: 'no_name',
        sector_code: 'autos',
        sector_name: 'Autos',
        weight: '30.00',
        detail: candidates ? 'No candidate yet in Autos: 30.00% unallocated.' : 'No shortlisted name in Autos: 30.00% unallocated.',
      },
    ],
    outside: candidates
      ? [
          {
            isin: 'INESUN01',
            symbol: 'SUNPHARMA',
            name: 'Sun Pharma',
            sector_code: 'healthcare',
            sector_name: 'Healthcare',
            detail: 'Healthcare has no weight in this run, so SUNPHARMA gets none.',
          },
        ]
      : [],
    mix: [
      { bucket: 'large', weight: candidates ? '16.00' : '30.00', share: '100.00', target: settings.mix_target?.large ?? null, gap: settings.mix_target ? '40.00' : null },
      { bucket: 'mid', weight: '0.00', share: '0.00', target: settings.mix_target?.mid ?? null, gap: settings.mix_target ? '-30.00' : null },
      { bucket: 'small', weight: '0.00', share: '0.00', target: settings.mix_target?.small ?? null, gap: settings.mix_target ? '-10.00' : null },
    ],
    waiting: [
      { item: 'drift', detail: 'Drift from target: waits for holdings.' },
      { item: 'review_thesis', detail: 'Review the thesis: waits for holdings.' },
    ],
    detail: null,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi() {
  let settings = DEFAULTS
  const reads: string[] = []
  const writes: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/candidates') return json({ run: null, groups: [] })
      if (key === 'GET /api/sectors/runs') return json({ runs: RUNS })
      if (key === 'GET /api/proposal') {
        reads.push(url.search)
        const source = (url.searchParams.get('source') ?? 'candidates') as ProposalSource
        return json(proposal(source, Number(url.searchParams.get('run_id') ?? 8), settings))
      }
      if (key === 'GET /api/proposal/settings') return json(settings)
      if (key === 'PUT /api/proposal/settings') {
        const body = (await request.json()) as { mix_target: { large: string; mid: string; small: string } | null }
        writes.push(body)
        const target = body.mix_target
        if (target && Number(target.large) + Number(target.mid) + Number(target.small) !== 100) {
          return json({ detail: 'The target mix sums to 90%. Make large, mid and small caps sum to 100%.' }, 422)
        }
        settings = {
          ...settings,
          mix_target: target ? { large: Number(target.large), mid: Number(target.mid), small: Number(target.small) } : null,
        }
        return json(settings)
      }
      return new Response('not found', { status: 404 })
    }),
  )
  return { reads, writes }
}

async function card() {
  return within((await screen.findByRole('heading', { name: 'Portfolio proposal' })).closest('section')!)
}

describe('Portfolio proposal', () => {
  it('shows each sector’s names, what stays unallocated and why, and what waits for holdings', async () => {
    stubApi()
    renderApp('/candidates')
    const found = await card()

    expect(found.getByText(/a proposal, not an order: you place every order yourself/)).toBeInTheDocument()
    const goods = within(await found.findByRole('table', { name: 'Capital goods names' }))
    expect(goods.getAllByRole('row')).toHaveLength(3)
    const bel = goods.getByText('BEL Ltd').closest('tr')!
    expect(within(bel).getByText('8.00%')).toBeInTheDocument()
    expect(within(bel).getByText('Held at the 8% stock cap.')).toBeInTheDocument()
    expect(found.getByText('Run weight 30.00%, placed 16.00%.')).toBeInTheDocument()
    expect(found.getByText(/Invested 16\.00%, unallocated 84\.00%/)).toBeInTheDocument()

    const unallocated = within(found.getByRole('list', { name: 'Unallocated' }))
    expect(unallocated.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '40.00% The run’s sector weights leave 40.00% unallocated.',
      '14.00% Every name in Capital goods is at the 8% stock cap, so the sector places 16.00% of its 30.00%: 14.00% unallocated.',
      '30.00% No candidate yet in Autos: 30.00% unallocated.',
    ])
    expect(found.getByText('Healthcare has no weight in this run, so SUNPHARMA gets none.')).toBeInTheDocument()
    expect(found.getByText(/No target mix is set; set one below to see the gap\./)).toBeInTheDocument()
    expect(within(found.getByRole('list', { name: 'Waiting for holdings' })).getAllByRole('listitem')).toHaveLength(2)
  })

  it('previews the shortlist and reads the run chosen', async () => {
    const { reads } = stubApi()
    const user = userEvent.setup()
    renderApp('/candidates')
    const found = await card()
    await found.findByRole('table', { name: 'Capital goods names' })

    const sources = within(found.getByRole('group', { name: 'Names' }))
    await user.click(sources.getByRole('button', { name: 'Shortlist preview' }))

    expect(sources.getByRole('button', { name: 'Shortlist preview' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() =>
      expect(within(found.getByRole('table', { name: 'Capital goods names' })).getAllByRole('row')).toHaveLength(6),
    )
    expect(found.getByText(/No shortlisted name in Autos: 30\.00% unallocated\./)).toBeInTheDocument()

    await user.selectOptions(found.getByLabelText('Run'), '7')
    await waitFor(() => expect(reads.at(-1)).toBe('?run_id=7&source=shortlist'))
    expect(reads[0]).toBe('?source=candidates')
  })

  it('shows a refused target mix and then the gap once one is saved', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/candidates')
    const found = await card()
    const settings = within(await found.findByRole('form', { name: 'Proposal settings' }))

    await user.click(settings.getByLabelText('Target mix of large, mid and small caps'))
    await user.type(settings.getByLabelText('Large, %'), '60')
    await user.type(settings.getByLabelText('Mid, %'), '20')
    await user.type(settings.getByLabelText('Small, %'), '10')
    await user.click(settings.getByRole('button', { name: 'Save settings' }))

    expect(await settings.findByRole('alert')).toHaveTextContent(
      'The target mix sums to 90%. Make large, mid and small caps sum to 100%.',
    )

    await user.clear(settings.getByLabelText('Mid, %'))
    await user.type(settings.getByLabelText('Mid, %'), '30')
    await user.click(settings.getByRole('button', { name: 'Save settings' }))

    expect(await settings.findByText('Settings saved. The proposal above uses them.')).toBeInTheDocument()
    expect(writes.at(-1)).toEqual({
      stock_weighting: 'equal',
      stock_cap: '8',
      sector_cap: '30',
      mix_target: { large: '60', mid: '30', small: '10' },
    })
    const mix = within(await found.findByRole('table', { name: 'Market-cap mix' }))
    const large = mix.getByText('Large cap').closest('tr')!
    expect(within(large).getByText('60%')).toBeInTheDocument()
    expect(within(large).getByText('+40.00 pp')).toBeInTheDocument()
  })
})
