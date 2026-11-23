import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Dossier, DossierSettings, PeerMetric, RedFlag, ValuationMonth } from '../api/dossier'
import type { Consensus } from '../api/reports'
import type { NewsPage } from '../api/news'
import { renderApp } from '../test/renderApp'
import { consensusOf, noReports, report } from '../test/reports'

const ISIN = 'INE249Z01020'

function metric(id: string, label: string, overrides: Partial<PeerMetric> = {}): PeerMetric {
  return {
    id,
    label,
    tier: 'A',
    weight: '3',
    unit: 'percent',
    direction: 'higher',
    formula: 'formula',
    stand_in: null,
    not_available: null,
    value: '56.2745',
    z: '1.7464',
    reason: null,
    note: null,
    median: '32.9294',
    rank: 2,
    with_value: 13,
    z_status: 'scored',
    ...overrides,
  }
}

function month(monthEnd: string, pe: string | null, earningsYield: string): ValuationMonth {
  return {
    month_end: monthEnd,
    close: '3188.80000000',
    close_day: monthEnd,
    eps: { year: '2026-03-01', rupees: '52.22000000' },
    pe,
    earnings_yield: earningsYield,
  }
}

function flag(id: string, label: string, status: RedFlag['status'], detail: string, standIn: string | null = null): RedFlag {
  return { id, label, rule: `${label} rule.`, stand_in: standIn, status, detail }
}

const FLAGS: RedFlag[] = [
  flag('promoter_falling', 'Promoter holding falling', 'raised', 'Promoters held 43.11% in Dec 2025 and 40.95% in Sep 2026.'),
  flag(
    'working_capital_absorbing',
    'Working capital absorbing cash',
    'clear',
    'Mar 2026: change in working capital ₹-5.00 crore.',
    'rising receivables or inventory days: Upstox sends neither',
  ),
  flag('current_assets_outgrowing', 'Current assets growing faster than revenue', 'no_data', 'Cannot judge: no current assets for Mar 2024.'),
  flag('pledge', 'Promoter pledge', 'not_built', 'No data source: Upstox sends no pledge figure.'),
]

function dossier(overrides: Partial<Dossier> = {}): Dossier {
  return {
    isin: ISIN,
    symbol: 'MCX',
    name: 'Multi Commodity Exchange of India Ltd.',
    sector_code: 'capital_markets',
    sector_name: 'Capital markets',
    bucket: 'mid',
    amfi_rank: 157,
    close: { day: '2026-11-18', close: '3619.00000000' },
    state: null,
    peers: {
      as_of: '2026-11-20T18:30:00+05:30',
      set_file: 'capital_markets.yaml',
      member: true,
      members: 13,
      composite: '1.8659',
      partial: false,
      rank: 2,
      ranked: 13,
      metrics: [
        metric('roe', 'Return on equity'),
        metric('eps_cagr_3y', 'EPS growth, 3-year CAGR', {
          value: '107.3933',
          z: '3.0000',
          median: '19.01665',
          rank: 1,
          with_value: 10,
          note: 'Adjusted for 5-for-1 split, ex-date 2 Jan 2026',
        }),
        metric('promoter_change_4q', 'Promoter holding change, 4 quarters', {
          unit: 'percentage_points',
          value: null,
          z: null,
          median: null,
          rank: null,
          with_value: 0,
          reason: 'no shareholding pattern 12 months before Sep 2026',
        }),
        metric('aum_growth', 'AUM growth', {
          tier: 'B',
          unit: null,
          direction: null,
          value: null,
          z: null,
          median: null,
          rank: null,
          with_value: 0,
          z_status: null,
          not_available: 'not available yet: needs document extraction',
        }),
      ],
    },
    valuation: {
      basis: 'consolidated',
      eps: { year: '2026-03-01', rupees: '52.22000000' },
      pe: '69.3029',
      earnings_yield: '1.4429',
      missing: null,
      history: [month('2026-09-30', '55.1000', '1.8149'), month('2026-10-31', '61.0647', '1.6376')],
      history_missing: null,
      note: 'Adjusted for 5-for-1 split, ex-date 2 Jan 2026',
      pe_standing: { median: '58.0824', percentile: '100.0000', months: 2 },
      earnings_yield_standing: { median: '1.7263', percentile: '0.0000', months: 2 },
      reverse_dcf: { discount_rate: '12.00', terminal_growth: '5.00', years: 10, growth: '26.08', missing: null },
    },
    red_flags: FLAGS,
    thesis: null,
    thesis_updated_at: null,
    ...overrides,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const MEMBERS = [
  { isin: ISIN, symbol: 'MCX', name: 'Multi Commodity Exchange of India Ltd.' },
  { isin: 'INE040A01034', symbol: 'HDFCBANK', name: 'HDFC Bank Ltd.' },
  { isin: 'INE090A01021', symbol: 'ICICIBANK', name: 'ICICI Bank Ltd.' },
]

const MCX_NEWS: NewsPage = {
  items: [
    {
      id: 7,
      source: 'upstox',
      heading: 'MCX shares hit a record high on volumes',
      summary: 'Average daily turnover rose in November.',
      link: 'https://upstox.com/news/market-news/stocks/mcx-record-high',
      published_at: '2026-11-19T11:05:00+05:30',
      published_sent: true,
      fetched_at: '2026-11-19T11:30:00+05:30',
      names: [{ isin: ISIN, symbol: 'MCX', name: 'Multi Commodity Exchange of India Ltd.' }],
    },
  ],
  total: 1,
  next_offset: null,
  sources: [{ source: 'upstox', label: 'Upstox', url: null }],
  followed: [],
}

function stubApi(found: Dossier = dossier(), reports: Consensus = noReports(ISIN), news: NewsPage = MCX_NEWS) {
  let settings: DossierSettings = { discount_rate: '12.00', terminal_growth: '5.00' }
  const writes: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      const key = `${request.method} ${url.pathname}`
      if (key === 'GET /api/universe') return json({ members: MEMBERS, sectors: [], on_upstox: null })
      if (key === 'GET /api/dossier/settings') return json(settings)
      if (key === 'PUT /api/dossier/settings') {
        const body = (await request.json()) as DossierSettings
        writes.push({ key, body })
        if (body.discount_rate === '5') return json({ detail: 'The discount rate (5.00%) must be above the terminal growth (5.00%).' }, 422)
        settings = { discount_rate: `${body.discount_rate}.00`, terminal_growth: body.terminal_growth }
        return json(settings)
      }
      if (key === `GET /api/dossier/${found.isin}`) return json(found)
      if (key === `GET /api/companies/${found.isin}/reports`) return json(reports)
      if (key === 'GET /api/news' && url.searchParams.get('isin') === found.isin) return json(news)
      if (key === 'POST /api/candidates') {
        writes.push({ key, body: await request.json() })
        return json({})
      }
      return json({ detail: 'No instrument has the ISIN.' }, 404)
    }),
  )
  return { writes }
}

describe('Dossier', () => {
  it('searches the Nifty 500 list by symbol or name and links to each company', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/dossier')

    const search = screen.getByLabelText('Symbol or name')
    await user.type(search, 'bank')
    const results = within(await screen.findByRole('list', { name: 'Matching companies' }))
    expect(results.getAllByRole('link').map((link) => link.textContent)).toEqual(['HDFC Bank Ltd.', 'ICICI Bank Ltd.'])

    await user.clear(search)
    await user.type(search, 'mcx')
    expect(await screen.findByText('1 company matches.')).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'Multi Commodity Exchange of India Ltd.' }))
    expect(await screen.findByRole('heading', { level: 2, name: 'Multi Commodity Exchange of India Ltd.' })).toBeInTheDocument()
    expect(document.title).toBe('Dossier · AlphaPulse')
  })

  it('heads the page with the company and offers to start research', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp(`/dossier/${ISIN}`)

    const header = within(await screen.findByRole('region', { name: 'Company' }))
    expect(header.getByText('Capital markets')).toBeInTheDocument()
    expect(header.getByText('Mid cap, rank 157')).toBeInTheDocument()
    expect(header.getByText('₹3,619.00')).toBeInTheDocument()
    expect(header.getByText(/on 18 Nov 2026/)).toBeInTheDocument()
    await user.click(header.getByRole('button', { name: 'Start research' }))
    await waitFor(() => expect(writes).toEqual([{ key: 'POST /api/candidates', body: { isin: ISIN, run_id: null } }]))
  })

  it('links a company being researched to the board', async () => {
    stubApi(dossier({ state: 'candidate' }))
    renderApp(`/dossier/${ISIN}`)

    const header = within(await screen.findByRole('region', { name: 'Company' }))
    expect(header.getByRole('link', { name: 'Candidate on the board' })).toHaveAttribute('href', `/candidates?isin=${ISIN}`)
  })

  it('shows the research tab and names what each planned tab needs', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp(`/dossier/${ISIN}`)

    const tabs = within(await screen.findByRole('tablist', { name: 'Dossier tabs' }))
    expect(tabs.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Research',
      'Chart (planned)',
      'News',
      'Your side (planned)',
    ])
    expect(tabs.getByRole('tab', { name: 'Research' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { name: 'Peer view' })).toBeInTheDocument()
    const ownership = within(screen.getByRole('region', { name: 'Fund ownership' }))
    expect(ownership.getByRole('button', { name: 'Load ownership' })).toBeEnabled()
    expect(vi.mocked(fetch).mock.calls.every(([request]) => request instanceof Request && new URL(request.url).origin === window.location.origin)).toBe(true)

    await user.click(tabs.getByRole('tab', { name: /^Chart/ }))
    expect(screen.getByRole('tabpanel')).toHaveTextContent('the candle chart and its indicators are not built yet')
    expect(screen.queryByRole('heading', { name: 'Peer view' })).not.toBeInTheDocument()
  })

  it('shows the company\'s news of the last 7 days and says when it is not followed', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp(`/dossier/${ISIN}`)

    const tabs = within(await screen.findByRole('tablist', { name: 'Dossier tabs' }))
    await user.click(tabs.getByRole('tab', { name: 'News' }))
    const panel = within(screen.getByRole('tabpanel'))
    const item = await panel.findByRole('article')
    expect(item).toHaveTextContent('Upstox · 19 Nov 2026, 11:05 IST')
    expect(within(item).getByRole('link', { name: /MCX shares hit a record high/ })).toHaveAttribute(
      'rel',
      'noopener noreferrer',
    )
    expect(within(item).queryByRole('list', { name: 'Names' })).not.toBeInTheDocument()
    expect(panel.getByText(/Upstox is asked only about names held, on the watchlist/)).toBeInTheDocument()
    expect(panel.getByRole('link', { name: 'All news' })).toHaveAttribute('href', `/news?isin=${ISIN}`)
  })

  it('compares each metric with the sector median and ranks it', async () => {
    stubApi()
    renderApp(`/dossier/${ISIN}`)

    const table = within(await screen.findByRole('region', { name: /^Peer view of/ }))
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Metric',
      'Value',
      'Sector median',
      'Rank',
      'Z',
      'Weight',
    ])
    const roe = within(table.getByRole('row', { name: /Return on equity/ }))
    expect(roe.getByText('56.27%')).toBeInTheDocument()
    expect(roe.getByText('32.93%')).toBeInTheDocument()
    expect(roe.getByText('2 of 13')).toBeInTheDocument()
    expect(roe.getByText('+1.75')).toBeInTheDocument()
    const eps = within(table.getByRole('row', { name: /EPS growth/ }))
    expect(eps.getByText('Adjusted')).toBeInTheDocument()
    expect(screen.getByText('Company score +1.87, ranked 2 of 13 in Capital markets.')).toBeInTheDocument()
    expect(
      screen.getByText('Promoter holding change, 4 quarters: no shareholding pattern 12 months before Sep 2026.'),
    ).toBeInTheDocument()
    expect(screen.getByText(/need document extraction: AUM growth\./)).toBeInTheDocument()
  })

  it('draws P/E against its own history with a table and states what the price assumes', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp(`/dossier/${ISIN}`)

    expect(await screen.findByText('69.30×')).toBeInTheDocument()
    expect(
      screen.getByText(
        'P/E 69.30× against its own median of 58.08× over 2 month ends: at or above 100% of them.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('EPS adjusted for 5-for-1 split, ex-date 2 Jan 2026.')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /^P\/E of the company at 2 month ends from 30 Sep 2026 to 31 Oct 2026/ })).toBeInTheDocument()
    const table = within(screen.getByRole('region', { name: 'P/E and earnings yield by month end' }))
    expect(table.getAllByRole('row')).toHaveLength(3)
    expect(table.getByText('61.06×')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Earnings yield' }))
    expect(screen.getByRole('img', { name: /^Earnings yield of the company/ })).toBeInTheDocument()

    const dcf = within(screen.getByRole('region', { name: 'Reverse DCF' }))
    expect(dcf.getByText(/The price assumes/)).toHaveTextContent('The price assumes 26.08% EPS growth a year for 10 years.')
    expect(dcf.getByText(/Price ₹3,619.00, basic EPS ₹52.22, discounted at 12.00% a year/)).toBeInTheDocument()
  })

  it('says why there is no history or reverse DCF', async () => {
    stubApi(
      dossier({
        valuation: {
          ...dossier().valuation,
          pe: null,
          history: [],
          history_missing: 'EPS from Mar 2023 to Mar 2026 is not on one share basis: implied shares rise 2.19 times',
          note: null,
          pe_standing: null,
          earnings_yield_standing: null,
          reverse_dcf: {
            discount_rate: '12.00',
            terminal_growth: '5.00',
            years: 10,
            growth: null,
            missing: 'EPS is ₹-4.50, and a reverse DCF needs positive earnings',
          },
        },
      }),
    )
    renderApp(`/dossier/${ISIN}`)

    expect(await screen.findByText(/^No history: EPS from Mar 2023 to Mar 2026 is not on one share basis/)).toBeInTheDocument()
    expect(screen.getByText('No reverse DCF: EPS is ₹-4.50, and a reverse DCF needs positive earnings.')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /P\/E of the company/ })).not.toBeInTheDocument()
  })

  it('saves the reverse DCF rates and shows a refusal', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp(`/dossier/${ISIN}`)

    const form = within(await screen.findByRole('form', { name: 'Reverse DCF settings' }))
    const rate = form.getByLabelText(/Discount rate/)
    await waitFor(() => expect(rate).toHaveValue('12.00'))
    await user.clear(rate)
    await user.type(rate, '5')
    await user.clear(form.getByLabelText(/Terminal growth/))
    await user.type(form.getByLabelText(/Terminal growth/), '5')
    await user.click(form.getByRole('button', { name: 'Save rates' }))

    expect(await form.findByRole('alert')).toHaveTextContent('The discount rate (5.00%) must be above the terminal growth')
    await user.clear(rate)
    await user.type(rate, '10')
    await user.click(form.getByRole('button', { name: 'Save rates' }))
    await waitFor(() =>
      expect(writes.at(-1)).toEqual({ key: 'PUT /api/dossier/settings', body: { discount_rate: '10', terminal_growth: '5' } }),
    )
  })

  it('says where reports are added when there is no candidate and none is entered', async () => {
    stubApi()
    renderApp(`/dossier/${ISIN}`)

    const card = within(await screen.findByRole('region', { name: 'Research reports' }))
    expect(card.getByText('Reports are added from the candidate sheet after Start research.')).toBeInTheDocument()
    expect(await card.findByText('No report on this company yet.')).toBeInTheDocument()
    expect(card.queryByRole('link', { name: /candidate sheet/ })).not.toBeInTheDocument()
    expect(card.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByText(/median target/)).not.toBeInTheDocument()
  })

  it('shows the consensus read only and the upside beside the reverse DCF', async () => {
    stubApi(dossier({ state: 'researching' }), consensusOf(ISIN))
    renderApp(`/dossier/${ISIN}`)

    const dcf = within(await screen.findByRole('region', { name: 'Reverse DCF' }))
    expect(await dcf.findByText(/The median target,/)).toHaveTextContent(
      'The median target, ₹1,450.00 from 1 of 1 current report, is Up ▲+20.83% from the latest close.',
    )
    expect(dcf.getByText(/The price assumes/)).toBeInTheDocument()

    const card = within(screen.getByRole('region', { name: 'Research reports' }))
    expect(card.getByRole('link', { name: 'Add or edit on the candidate sheet' })).toHaveAttribute(
      'href',
      `/candidates?isin=${ISIN}`,
    )
    expect(card.getByText(/A consensus of the reports you uploaded only/)).toBeInTheDocument()
    const summary = within(card.getByLabelText('Consensus'))
    expect(summary.getByText(/1 of 2\. Reports dated before 20 May 2026 are stale/)).toBeInTheDocument()
    expect(summary.getByText('Buy 1')).toBeInTheDocument()
    const reports = within(card.getByRole('list', { name: 'Reports, newest first' })).getAllByRole('listitem')
    expect(reports.map((item) => within(item).queryByText('Stale, over 6 months old') !== null)).toEqual([false, true])
    expect(card.queryByRole('button', { name: /Edit|Delete|Add report/ })).not.toBeInTheDocument()
  })

  it('leaves out the upside while every report is stale', async () => {
    const stale = consensusOf(ISIN)
    stubApi(
      dossier({ state: 'researching' }),
      {
        ...stale,
        reports: stale.reports.map((item) => ({ ...item, stale: true })),
        summary: { ...noReports(ISIN).summary },
      },
    )
    renderApp(`/dossier/${ISIN}`)

    const card = within(await screen.findByRole('region', { name: 'Research reports' }))
    expect(await card.findAllByText('Stale, over 6 months old')).toHaveLength(2)
    expect(within(card.getByLabelText('Consensus')).getByText('No current report.')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: 'Reverse DCF' })).queryByText(/median target/)).not.toBeInTheDocument()
  })

  it('says when the current reports have no target', async () => {
    const found = consensusOf(ISIN)
    stubApi(dossier(), {
      ...found,
      reports: [report({ target_price: null, target_citation: null, upside: null })],
      summary: { ...found.summary, with_target: 0, median_target: null, upside: null },
    })
    renderApp(`/dossier/${ISIN}`)

    const dcf = within(await screen.findByRole('region', { name: 'Reverse DCF' }))
    expect(await dcf.findByText('The 1 current report has no target, so there is no upside to compare.')).toBeInTheDocument()
  })

  it('lists each red flag with its state, rule and numbers', async () => {
    stubApi()
    renderApp(`/dossier/${ISIN}`)

    expect(await screen.findByText('1 flag is raised.')).toBeInTheDocument()
    const items = screen.getAllByRole('listitem').filter((item) => item.textContent?.includes('rule.') || item.textContent?.includes('No data source'))
    const promoter = within(items.find((item) => item.textContent?.startsWith('Promoter holding falling'))!)
    expect(promoter.getByText('Raised')).toBeInTheDocument()
    expect(promoter.getByText('Promoters held 43.11% in Dec 2025 and 40.95% in Sep 2026.')).toBeInTheDocument()
    const capital = within(items.find((item) => item.textContent?.startsWith('Working capital'))!)
    expect(capital.getByText('Clear')).toBeInTheDocument()
    expect(capital.getByText('Stand-in')).toBeInTheDocument()
    expect(capital.getByText('Stands in for rising receivables or inventory days: Upstox sends neither.')).toBeInTheDocument()
    const pledge = within(items.find((item) => item.textContent?.startsWith('Promoter pledge'))!)
    expect(pledge.getByText('Not built')).toBeInTheDocument()
  })

  it('shows the thesis read only with a link to edit it', async () => {
    stubApi(
      dossier({
        state: 'researching',
        thesis: { why_company: 'Monopoly exchange.', why_now: null, must_go_right: null, proves_wrong: null, exit_triggers: null },
        thesis_updated_at: '2026-11-20T16:05:00+05:30',
      }),
    )
    renderApp(`/dossier/${ISIN}`)

    expect(await screen.findByText('Monopoly exchange.')).toBeInTheDocument()
    expect(screen.getAllByText('Not written')).toHaveLength(4)
    expect(screen.getByRole('link', { name: 'Edit on the candidate board' })).toHaveAttribute('href', `/candidates?isin=${ISIN}`)
    expect(screen.queryByRole('textbox', { name: 'Why this company' })).not.toBeInTheDocument()
  })

  it('says when a company cannot be found', async () => {
    stubApi()
    renderApp('/dossier/INE000000000')

    expect(await screen.findByRole('alert')).toHaveTextContent('No instrument has the ISIN.')
  })
})
