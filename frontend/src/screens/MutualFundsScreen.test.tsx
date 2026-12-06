import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Advice, HeldFund, ListedFund, ShortlistRole, Shortlists } from '../api/mutualFunds'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function listed(code: number, name: string, ter: string): ListedFund {
  return {
    amfi_code: code,
    name,
    amc: 'Test AMC',
    category: 'index_fund',
    category_label: 'Index Fund',
    index: 'nifty_50',
    ter_pct: ter,
    return_1y_pct: '8.10',
    cagr_3y_pct: '12.40',
    cagr_5y_pct: null,
    worst_12_months_pct: '-9.80',
    whole_months: 40,
  }
}

function role(overrides: Partial<ShortlistRole>): ShortlistRole {
  return {
    key: 'nifty_50',
    ranking: 'index_cost',
    categories: ['index_fund'],
    index: 'nifty_50',
    months: 12,
    no_losing_month: false,
    ter_at_or_below_median: false,
    needs_equity_class: false,
    optional: false,
    candidates: 26,
    passed: 19,
    median_ter_pct: null,
    funds: [listed(1, 'Navi Nifty 50 Index Fund', '0.1'), listed(2, 'Kotak Nifty 50 Index Fund', '0.1278')],
    awaiting_tax_class: [],
    left_out: [{ why: 'short_history', count: 7, withheld: true }],
    ...overrides,
  }
}

const RULE = {
  safe_months: 36,
  index_months: 12,
  active_months: 60,
  show: 3,
  index_ter_gap_pct: '0.2',
  equity_floor_years: '3',
  flat_months: 3,
  min_quartile_peers: 8,
}

const SHORTLISTS: Shortlists = {
  as_of: '2026-11-30',
  ter_month: '2026-11-01',
  rule: RULE,
  buckets: [
    {
      bucket: 'emergency',
      default_horizon_years: null,
      horizon_from: null,
      horizon_below: null,
      parts: [
        {
          part: 'all',
          roles: [
            role({ key: 'overnight', ranking: 'return', categories: ['overnight'], index: null, months: 36, no_losing_month: true, ter_at_or_below_median: true, median_ter_pct: '0.1', funds: [] }),
          ],
        },
      ],
    },
    {
      bucket: 'short',
      default_horizon_years: '2',
      horizon_from: '0.5',
      horizon_below: '3',
      parts: [
        {
          part: 'all',
          roles: [
            role({
              key: 'arbitrage',
              ranking: 'return',
              categories: ['arbitrage'],
              index: null,
              months: 36,
              needs_equity_class: true,
              funds: [],
              awaiting_tax_class: [listed(9, 'Sundaram Arbitrage Fund', '0.3')],
              left_out: [{ why: 'tax_class', count: 11, withheld: true }],
            }),
          ],
        },
      ],
    },
    { bucket: 'medium', default_horizon_years: '5', horizon_from: '3', horizon_below: '7', parts: [] },
    {
      bucket: 'long',
      default_horizon_years: '10',
      horizon_from: '7',
      horizon_below: '61',
      parts: [
        {
          part: 'all',
          roles: [
            role({}),
            role({ key: 'small_cap', ranking: 'cost', categories: ['small_cap'], index: null, months: 60, ter_at_or_below_median: true, median_ter_pct: '0.92' }),
          ],
        },
      ],
    },
  ],
}

function held(overrides: Partial<HeldFund>): HeldFund {
  return {
    account_id: 4,
    folio: '1234567/89',
    amc: 'Test AMC',
    fund: { amfi_code: 3001, name: 'Some Flexi Cap Fund', amc: 'Test AMC', category: 'flexi_cap', category_label: 'Flexi Cap', index: null },
    plan: 'regular',
    option: 'Growth',
    ter_pct: '1.6',
    units: '100',
    nav: '16.1',
    nav_date: '2026-12-04',
    value: '1610.00',
    bucket: 'long',
    bucket_assumed: true,
    years_left: '10',
    verdict: 'switch_to_direct',
    reason: 'regular_plan',
    also: null,
    peer: { amfi_code: 3002, name: 'Some Flexi Cap Fund Direct', amc: 'Test AMC', category: 'flexi_cap', category_label: 'Flexi Cap', index: null },
    peer_ter_pct: '0.6',
    ter_gap_pct: '1',
    figures: {},
    when: { kind: 'now', on: null, wait_for: [], cost_of_staying: '161.00' },
    now: { on: '2026-12-07', tax: '0.00', tax_gap: null, load: null, load_gap: 'No exit load is entered for this scheme, so its load is not counted.' },
    then: null,
    unlocks_on: null,
    gaps: [],
    ...overrides,
  }
}

const ADVICE: Advice = {
  today: '2026-12-07',
  as_of: '2026-11-30',
  ter_month: '2026-11-01',
  goals: [
    { bucket: 'emergency', horizon_years: null, horizon_assumed: false, amount: null, equity_share_pct: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
    { bucket: 'short', horizon_years: '2', horizon_assumed: true, amount: null, equity_share_pct: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
    { bucket: 'medium', horizon_years: '5', horizon_assumed: true, amount: null, equity_share_pct: null, equity_band_low_pct: '50', equity_band_high_pct: '60', updated_at: null },
    { bucket: 'long', horizon_years: '10', horizon_assumed: true, amount: null, equity_share_pct: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
  ],
  holdings: [
    held({}),
    held({
      fund: { amfi_code: 3021, name: 'Banking Opportunities Fund', amc: 'Test AMC', category: 'sectoral_thematic', category_label: 'Sectoral / Thematic', index: null },
      plan: 'direct',
      verdict: 'exit_misfit',
      reason: 'sectoral_thematic',
      peer: null,
      peer_ter_pct: null,
      ter_gap_pct: null,
      when: { kind: 'after', on: '2027-09-16', wait_for: ['long_term'], cost_of_staying: null },
      now: { on: '2026-12-07', tax: '22.00', tax_gap: null, load: '0.00', load_gap: null },
    }),
    held({
      fund: { amfi_code: 3031, name: 'Some Balanced Advantage Fund', amc: 'Test AMC', category: 'balanced_advantage', category_label: 'Balanced Advantage', index: null },
      also: 'not_judged',
      when: { kind: 'tax_unknown', on: null, wait_for: [], cost_of_staying: null },
      now: { on: '2026-12-07', tax: null, tax_gap: 'This scheme’s tax class needs review.', load: null, load_gap: null },
    }),
  ],
}

interface Calls {
  puts: { path: string; body: unknown }[]
}

/** A role's own section, which its table's scroll region shares a name with. */
function roleSection(name: string) {
  const section = screen.getByRole('heading', { name }).closest('section')
  if (!section) throw new Error(`No section for ${name}.`)
  return within(section)
}

function stub(advice: Advice | Response = ADVICE, auth: Record<string, unknown> = {}): Calls {
  const calls: Calls = { puts: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/auth/state') {
        return json({ password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null, ...auth })
      }
      if (url.pathname === '/api/mutual-funds/shortlists') return json(SHORTLISTS)
      if (url.pathname === '/api/mutual-funds/advice') return advice instanceof Response ? advice : json(advice)
      if (request.method === 'PUT') {
        const body: unknown = await request.json()
        calls.puts.push({ path: url.pathname, body })
        if (url.pathname.startsWith('/api/mutual-funds/goals/')) {
          if ((body as { horizon_years?: string }).horizon_years === '4') {
            return json({ detail: 'The short goal’s horizon is from 0.5 years and under 3 years.' }, 422)
          }
          return json(ADVICE.goals[1])
        }
        return new Response(null, { status: 204 })
      }
      return json({})
    }),
  )
  return calls
}

describe('Mutual funds', () => {
  it('shows the unlock card while the portfolio is locked', async () => {
    stub(ADVICE, { portfolio_lock_set: true })
    renderApp('/mutual-funds')
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText('Some Flexi Cap Fund')).not.toBeInTheDocument()
  })

  it('shows each held fund with its verdict, reason, when and the cost of acting', async () => {
    stub()
    renderApp('/mutual-funds')
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    const rows = table.getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)

    const flexi = within(rows[0]!)
    expect(flexi.getByText('Switch to direct')).toBeInTheDocument()
    expect(flexi.getByText('The regular plan pays a distributor 1.00% a year more than Some Flexi Cap Fund Direct, the same fund.')).toBeInTheDocument()
    expect(flexi.getByText('Act now.')).toBeInTheDocument()
    expect(flexi.getByText('Selling all on 7 Dec 2026: ₹0 tax, exit load not counted.')).toBeInTheDocument()
    expect(flexi.getByText('Judged on NAVs to 30 Nov 2026 and TERs for Nov 2026.')).toBeInTheDocument()
    expect(within(flexi.getByRole('list', { name: 'What is missing' })).getByText(/No exit load is entered/)).toBeInTheDocument()
    expect(flexi.getByLabelText('Long term (assumed from its category)')).toHaveValue('')

    const sector = within(rows[1]!)
    expect(sector.getByText('Exit')).toBeInTheDocument()
    expect(sector.getByText('Wait until 16 Sep 2027, when the last units turn long-term and are taxed less.')).toBeInTheDocument()

    const hybrid = within(rows[2]!)
    expect(hybrid.getByText('Whether the fund itself suits the goal is not judged yet.')).toBeInTheDocument()
    expect(hybrid.getByText('The tax of selling could not be worked out, so no day is given.')).toBeInTheDocument()
    expect(hybrid.getByText('This scheme’s tax class needs review.')).toBeInTheDocument()
  })

  it('says how to add a fund when none is held', async () => {
    stub({ ...ADVICE, holdings: [] })
    renderApp('/mutual-funds')
    expect(await screen.findByText('No fund in a folio yet')).toBeInTheDocument()
  })

  it('keeps the shortlists when the verdicts fail', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/mutual-funds')
    expect(await screen.findByText('The verdicts on your funds could not be worked out.')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Overnight funds' })).toBeInTheDocument()
  })

  it('moves a held fund to another goal', async () => {
    const calls = stub()
    renderApp('/mutual-funds')
    const [picker] = await screen.findAllByLabelText('Long term (assumed from its category)')
    await userEvent.selectOptions(picker!, 'short')
    await vi.waitFor(() => expect(calls.puts).toEqual([{ path: '/api/mutual-funds/holdings/4/3001/bucket', body: { bucket: 'short' } }]))
  })

  it('saves a goal and shows a refusal beside it', async () => {
    const calls = stub()
    renderApp('/mutual-funds')
    const form = within(await screen.findByRole('form', { name: 'Short term goal' }))
    expect(form.getByText('2 years (assumed)')).toBeInTheDocument()
    await userEvent.type(form.getByLabelText('Years until needed'), '4')
    await userEvent.click(form.getByRole('button', { name: 'Save' }))
    expect(await form.findByRole('alert')).toHaveTextContent('The short goal’s horizon is from 0.5 years and under 3 years.')
    expect(calls.puts[0]).toEqual({ path: '/api/mutual-funds/goals/short', body: { horizon_years: '4', amount: null, equity_share_pct: null } })
    expect(form.getByLabelText('Years until needed')).toHaveAttribute('aria-invalid', 'true')
  })

  it('names the medium goal’s equity band as judgment', async () => {
    stub()
    renderApp('/mutual-funds')
    const form = within(await screen.findByRole('form', { name: 'Medium term goal' }))
    expect(form.getByText(/50 to 60% for 5 years left.*judgment, not evidence/)).toBeInTheDocument()
  })

  it('lists funds per goal with why they passed and what was left out', async () => {
    stub()
    renderApp('/mutual-funds?goal=long')
    expect(await screen.findByText('Returns are to 30 Nov 2026; TERs are AMFI’s for Nov 2026.')).toBeInTheDocument()
    const goals = within(screen.getByRole('navigation', { name: 'Goals' }))
    expect(goals.getByRole('link', { name: 'Long term' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByText(/Money not needed for 7 years or more/)).toBeInTheDocument()

    const nifty = roleSection('Nifty 50 index funds')
    const rows = nifty.getAllByRole('row').slice(1)
    expect(rows.map((row) => within(row).getAllByRole('cell')[0]!.textContent)).toEqual(['Navi Nifty 50 Index FundAMFI 1', 'Kotak Nifty 50 Index FundAMFI 2'])
    expect(nifty.getByText(/Cheapest TER first: the same index earns the same return before costs/)).toBeInTheDocument()
    expect(nifty.getByText('26 candidates, 19 passed. Left out: 7 too young, or their history is not stored yet. 7 of them wait for data rather than failing a test.')).toBeInTheDocument()

    const small = roleSection('Small cap funds')
    expect(small.getByText(/They are not predictive/)).toBeInTheDocument()
    expect(nifty.queryByText(/They are not predictive/)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Not judged yet' })).toBeInTheDocument()
  })

  it('shows arbitrage funds that wait for a tax class', async () => {
    stub()
    renderApp('/mutual-funds?goal=short')
    await screen.findByRole('heading', { name: 'Arbitrage funds' })
    const arbitrage = roleSection('Arbitrage funds')
    expect(arbitrage.getByText('No fund passes every test yet.')).toBeInTheDocument()
    expect(arbitrage.getByText(/wait for your tax class/)).toBeInTheDocument()
    expect(arbitrage.getByText('Sundaram Arbitrage Fund · TER 0.30%')).toBeInTheDocument()
  })
})
