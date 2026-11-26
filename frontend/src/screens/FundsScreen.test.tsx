import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ExitLoad, ExitLoadInput } from '../api/exitLoads'
import type { Fund, FundDetail, FundList, RollingHorizon, RollingWindow } from '../api/funds'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function fund(overrides: Partial<Fund> = {}): Fund {
  return {
    amfi_code: 122639,
    name: 'Parag Parikh Flexi Cap Fund - Direct Plan - Growth',
    amc: 'PPFAS Mutual Fund',
    category: 'Equity Scheme - Flexi Cap Fund',
    plan: 'direct',
    option: 'Growth',
    pays_out: false,
    tax_class: 'equity_oriented_fund',
    nav: '96.1234',
    nav_date: '2026-11-13',
    ter_percent: '0.68',
    ter_date: '2026-11-19',
    median_3y_percent: '18.42',
    windows_3y: 60,
    beats_3y: 51,
    benchmarked_3y: 60,
    consistency_3y_percent: '85',
    ...overrides,
  }
}

const LIST: FundList = {
  newest_nav_date: '2026-11-13',
  live_from: '2026-10-14',
  total: 2,
  offset: 0,
  limit: 50,
  funds: [
    fund(),
    fund({
      amfi_code: 120503,
      name: 'Quantum Liquid Fund - Direct Plan - Growth',
      category: 'Debt Scheme - Liquid Fund',
      tax_class: 'specified_debt_fund',
      ter_percent: null,
      ter_date: null,
      median_3y_percent: null,
      windows_3y: null,
      beats_3y: null,
      benchmarked_3y: null,
      consistency_3y_percent: null,
    }),
  ],
  categories: [
    { key: 'debt scheme - liquid fund', label: 'Debt Scheme - Liquid Fund', count: 40 },
    { key: 'equity scheme - flexi cap fund', label: 'Equity Scheme - Flexi Cap Fund', count: 120 },
  ],
}

function rollingWindow(monthEnd: string, cagr: string, median: string | null): RollingWindow {
  return {
    month_end: monthEnd,
    start: '2021-10-29',
    start_nav: '50.5',
    end: monthEnd,
    end_nav: '96.1234',
    cagr_percent: cagr,
    category_median_percent: median,
    beat: median == null ? null : Number(cagr) > Number(median),
  }
}

function horizon(years: number, overrides: Partial<RollingHorizon> = {}): RollingHorizon {
  return {
    years,
    window_count: 12,
    median_percent: '18.42',
    p10_percent: '-2.5',
    p90_percent: '30.1',
    benchmarked: 2,
    beats: 1,
    consistency_percent: '50',
    peers: 14,
    point: { start: '2023-11-13', start_nav: '60', end: '2026-11-13', end_nav: '96.1234', cagr_percent: '16.99' },
    windows: [rollingWindow('2026-09-30', '17.1', '15'), rollingWindow('2026-10-31', '12.5', '14')],
    ...overrides,
  }
}

const DETAIL: FundDetail = {
  scheme: {
    amfi_code: 122639,
    name: 'Parag Parikh Flexi Cap Fund - Direct Plan - Growth',
    amc: 'PPFAS Mutual Fund',
    category: 'Equity Scheme - Flexi Cap Fund',
    plan: 'direct',
    option: 'Growth',
    isin_payout_or_growth: 'INF879O01027',
    isin_reinvestment: null,
    latest_nav: { nav: '96.1234', nav_date: '2026-11-13', source: 'amfi', artifact: null },
  },
  category_key: 'equity scheme - flexi cap fund',
  tax_class: { tax_class: 'equity_oriented_fund', derived_class: 'equity_oriented_fund', overridden: false },
  pays_out: false,
  live: true,
  latest_nav_date: '2026-11-13',
  newest_nav_date: '2026-11-13',
  navs: [
    { nav_date: '2025-11-12', nav: '120' },
    { nav_date: '2025-11-13', nav: '60' },
    { nav_date: '2025-12-31', nav: '85' },
    { nav_date: '2026-09-30', nav: '90' },
    { nav_date: '2026-10-30', nav: '101.25' },
    { nav_date: '2026-11-12', nav: '97' },
    { nav_date: '2026-11-13', nav: '96.1234' },
  ],
  ter: {
    basis: 'direct',
    lines: [{ nsdl_code: 'PPFA/O/E/FCF/13/04/0001', name: 'Parag Parikh Flexi Cap Fund', category: 'Equity Scheme - Flexi Cap Fund' }],
    months: [
      {
        month: '2026-11-01',
        ter_date: '2026-11-19',
        nsdl_code: 'PPFA/O/E/FCF/13/04/0001',
        ter_percent: '0.68',
        regular_base_percent: '1.04',
        regular_total_percent: '1.29',
        direct_base_percent: '0.52',
        direct_total_percent: '0.68',
        components: [{ plan: 'direct', label: 'Brokerage cost (%)', value_percent: '0.01' }],
        artifact: { id: 7, name: 'https://www.amfiindia.com/api/populate-te-rdata-revised?Month=11-2026', sha256: 'ab', fetched_at: '2026-11-21T08:00:00+05:30' },
      },
    ],
  },
  rolling: {
    as_of: '2026-11-13',
    computed_at: '2026-11-14T00:15:00+05:30',
    lookback_years: 5,
    min_windows: 12,
    min_peers: 3,
    max_gap_days: 7,
    horizons: [horizon(1), horizon(3), horizon(5, { window_count: 4, median_percent: null, p10_percent: null, p90_percent: null })],
  },
  rolling_reason: null,
}

const NO_LOAD: ExitLoad = {
  amfi_code: 122639,
  name: 'Parag Parikh Flexi Cap Fund - Direct Plan - Growth',
  amc: 'PPFAS Mutual Fund',
  plan: 'direct',
  option: 'Growth',
  schedule: null,
  not_entered: 'No exit load is entered for this scheme. AMFI’s files do not carry exit loads, so enter it from the scheme document; until then the sell preview shows none.',
}

function stubApi(detail: FundDetail = DETAIL, load: ExitLoad = NO_LOAD) {
  const lists: URLSearchParams[] = []
  const writes: ExitLoadInput[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/funds') {
        lists.push(url.searchParams)
        return json(LIST)
      }
      if (url.pathname === `/api/funds/${detail.scheme.amfi_code}`) return json(detail)
      if (url.pathname === `/api/exit-loads/${detail.scheme.amfi_code}`) {
        if (request.method === 'PUT') {
          const body = (await request.json()) as ExitLoadInput
          writes.push(body)
          return json({ ...NO_LOAD, schedule: { ...body, tiers: body.tiers.map((tier) => ({ ...tier, load_percent: `${tier.load_percent}.0000` })), note: body.note ?? null, summary: '1% within 365 days; nil after 365 days.', updated_at: '2026-11-21T05:00:00+05:30' }, not_entered: null })
        }
        return json(load)
      }
      return json({ detail: 'no scheme with AMFI code 1' }, 404)
    }),
  )
  return { lists, writes }
}

describe('Funds', () => {
  it('lists live schemes with their TER, 3-year median and consistency', async () => {
    stubApi()
    renderApp('/funds')

    const table = within(await screen.findByRole('table', { name: 'Live schemes' }))
    const rows = table.getAllByRole('row').slice(1)
    expect(within(rows[0]!).getByRole('link', { name: 'Parag Parikh Flexi Cap Fund - Direct Plan - Growth' })).toHaveAttribute(
      'href',
      '/funds/122639',
    )
    expect(rows[0]).toHaveTextContent('0.68%')
    expect(rows[0]).toHaveTextContent('▲+18.42%')
    expect(rows[0]).toHaveTextContent('85% of 60')
    expect(rows[1]).toHaveTextContent('No TER')
    expect(rows[1]).toHaveTextContent('Too little history')
    expect(screen.getByText(/NAVs to 13 Nov 2026/)).toBeInTheDocument()
    expect(document.title).toBe('Funds · AlphaPulse')
  })

  it('sends the category, tax class, search and sort it is given', async () => {
    const { lists } = stubApi()
    const user = userEvent.setup()
    renderApp('/funds')
    await screen.findByRole('table', { name: 'Live schemes' })

    await user.selectOptions(screen.getByLabelText('SEBI category'), 'equity scheme - flexi cap fund')
    await user.selectOptions(screen.getByLabelText('Tax class'), 'equity_oriented_fund')
    await user.selectOptions(screen.getByLabelText('Sort by'), 'ter')
    await user.type(screen.getByLabelText('Name, AMFI code or ISIN'), 'parag')

    await waitFor(() => {
      const last = lists[lists.length - 1]!
      expect(Object.fromEntries(last)).toEqual({
        category: 'equity scheme - flexi cap fund',
        tax_class: 'equity_oriented_fund',
        q: 'parag',
        sort: 'ter',
        offset: '0',
        limit: '50',
      })
    })
    expect(lists[0]!.get('sort')).toBe('median_3y')
  })

  it('opens a scheme sheet with the NAV chart, rolling returns and TER history', async () => {
    stubApi()
    renderApp('/funds/122639')

    const sheet = within(await screen.findByRole('dialog', { name: DETAIL.scheme.name }))
    expect(await sheet.findByRole('heading', { name: 'NAV' })).toBeInTheDocument()
    expect(sheet.getByRole('img', { name: /NAV at the last NAV date of each month, 5 months/ })).toBeInTheDocument()
    const horizons = within(sheet.getByRole('table', { name: 'Rolling returns by horizon' }))
    const three = horizons.getAllByRole('row')[2]!
    expect(three).toHaveTextContent('3 years')
    expect(three).toHaveTextContent('▼−2.50%')
    expect(three).toHaveTextContent('50% of 2')
    const five = horizons.getAllByRole('row')[3]!
    expect(five).toHaveTextContent('5 years')
    expect(sheet.getByText(/Parag Parikh Flexi Cap Fund \(PPFA\/O\/E\/FCF\/13\/04\/0001\)/)).toBeInTheDocument()
    expect(within(sheet.getByRole('table', { name: 'TER by month' })).getAllByRole('row')[1]).toHaveTextContent('Nov 2026')
  })

  it('heads the NAV chart with the latest NAV, its change since the NAV before and the 52-week range', async () => {
    stubApi()
    renderApp('/funds/122639')

    const sheet = within(await screen.findByRole('dialog', { name: DETAIL.scheme.name }))
    const region = await sheet.findByRole('region', { name: 'NAV' })
    const nav = within(region)
    expect(nav.getByText('₹96.1234')).toBeInTheDocument()
    expect(nav.getByText('AMFI NAV · 13 Nov 2026')).toBeInTheDocument()
    expect(region).toHaveTextContent('Down ▼−₹0.88 (Down ▼−0.90%)')
    expect(nav.getByText('since 12 Nov 2026')).toBeInTheDocument()
    expect(nav.getByText('End of day')).toBeInTheDocument()
    expect(nav.getByText(/52-week low/)).toHaveTextContent('52-week low ₹85 · high ₹101.25')
    expect(sheet.queryByText(/NAV dated/)).not.toBeInTheDocument()
  })

  it("shows every figure's working in the drawer", async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/funds/122639')
    await screen.findByRole('table', { name: 'Rolling returns by horizon' })

    await user.click(screen.getByRole('button', { name: 'Median of 3 years rolling returns, how was this calculated' }))
    let drawer = within(screen.getByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('Window ending 31 Oct 2026')).toBeInTheDocument()
    expect(drawer.getByText(/Rank 1 \+ \(12 − 1\) × 0.5 = 6.5/)).toBeInTheDocument()
    expect(drawer.getByText('(₹96.1234 ÷ ₹50.5)^(1 ÷ 3) − 1')).toBeInTheDocument()
    await user.click(drawer.getByRole('button', { name: 'Close' }))

    await user.click(screen.getByRole('button', { name: '3 years windows that beat the category median, how was this calculated' }))
    drawer = within(screen.getByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('+17.10% against +15.00%')).toBeInTheDocument()
    expect(drawer.getByText('1 ÷ 2 × 100')).toBeInTheDocument()
    await user.click(drawer.getByRole('button', { name: 'Close' }))

    await user.click(screen.getByRole('button', { name: 'TER for Nov 2026, how was this calculated' }))
    drawer = within(screen.getByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('0.68% a year')).toBeInTheDocument()
    expect(drawer.getByText('Direct plan, Brokerage cost')).toBeInTheDocument()
    expect(drawer.getByText(/the Direct plan total, since this is a direct plan/)).toBeInTheDocument()
  })

  it('says why a stopped scheme has no rolling returns', async () => {
    stubApi({
      ...DETAIL,
      live: false,
      latest_nav_date: '2026-08-31',
      rolling: null,
      rolling_reason: 'Its NAV stopped on 2026-08-31: no NAV in the 30 days before the newest stored NAV, so it is skipped as merged or closed.',
      ter: { basis: null, lines: [], months: [] },
    })
    renderApp('/funds/122639')

    expect(await screen.findByText(/Its NAV stopped on 2026-08-31/)).toBeInTheDocument()
    expect(screen.getByText(/No NAV since 31 Aug 2026/)).toBeInTheDocument()
    expect(screen.getByText(/AMFI's TER file has no line matched to this scheme/)).toBeInTheDocument()
  })

  it('enters an exit load from the scheme document on the scheme sheet', async () => {
    const { writes } = stubApi()
    const user = userEvent.setup()
    renderApp('/funds/122639')

    const section = within(await screen.findByRole('region', { name: 'Exit load' }))
    expect(await section.findByText(/No exit load is entered for this scheme/)).toBeInTheDocument()
    await user.click(section.getByRole('button', { name: 'Enter exit load' }))
    const form = within(section.getByRole('form', { name: 'Exit load schedule' }))
    expect(form.getByRole('button', { name: 'Save exit load' })).toBeDisabled()
    await user.type(form.getByLabelText('Tier 1: within (days)'), '365')
    await user.type(form.getByLabelText('Tier 1: load (%)'), '1')
    await user.type(form.getByLabelText('Scheme document link'), 'https://amc.ppfas.com/sid.pdf')
    await user.click(form.getByRole('button', { name: 'Add tier' }))
    expect(form.getByLabelText('Tier 2: within (days)')).toBeInTheDocument()
    await user.click(form.getByRole('button', { name: 'Remove tier 2' }))
    await user.type(form.getByLabelText('Note (optional)'), '10% of units free each year')
    await user.click(form.getByRole('button', { name: 'Save exit load' }))

    await waitFor(() => expect(writes).toHaveLength(1))
    expect(writes[0]).toMatchObject({
      unit: 'days',
      tiers: [{ within: 365, load_percent: '1' }],
      document_url: 'https://amc.ppfas.com/sid.pdf',
      note: '10% of units free each year',
    })
  })

  it('shows an entered exit load with its tiers, note and document', async () => {
    stubApi(DETAIL, {
      ...NO_LOAD,
      not_entered: null,
      schedule: {
        unit: 'months',
        tiers: [
          { within: 12, load_percent: '1.0000' },
          { within: 24, load_percent: '0.5000' },
        ],
        document_url: 'https://amc.ppfas.com/sid.pdf',
        checked_on: '2026-11-21',
        note: '10% of units free each year.',
        summary: '1% within 12 months; 0.5% within 24 months; nil after 24 months.',
        updated_at: '2026-11-21T05:00:00+05:30',
      },
    })
    renderApp('/funds/122639')

    const section = within(await screen.findByRole('region', { name: 'Exit load' }))
    const tiers = within(await section.findByRole('list', { name: 'Exit load tiers' }))
    expect(tiers.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      '1% if redeemed within 12 months of allotment',
      '0.5% if redeemed within 24 months of allotment',
      'Nil after 24 months',
    ])
    expect(section.getByText(/Shown, not computed/)).toBeInTheDocument()
    expect(section.getByRole('link', { name: 'the scheme document' })).toHaveAttribute('href', 'https://amc.ppfas.com/sid.pdf')
    expect(section.getByText(/checked on 21 Nov 2026/)).toBeInTheDocument()
  })

  it('reads at 320 px with no figure hidden behind a sideways scroll', async () => {
    stubApi()
    vi.stubGlobal('innerWidth', 320)
    window.dispatchEvent(new Event('resize'))
    renderApp('/funds')

    const table = await screen.findByRole('table', { name: 'Live schemes' })
    // Stacked tables carry the table roles themselves, so each cell reads on its own.
    expect(table).toHaveAttribute('role', 'table')
    expect(within(table).getAllByText('3-year median').length).toBeGreaterThan(0)
  })
})
