import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Advice, HeldFund, ListedFund, SaleCost, ShortlistRole, Shortlists } from '../api/mutualFunds'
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
      horizon_most: null,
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
      horizon_most: null,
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
    { bucket: 'medium', default_horizon_years: '5', horizon_from: '3', horizon_below: '7', horizon_most: null, parts: [] },
    {
      bucket: 'long',
      default_horizon_years: '10',
      horizon_from: '7',
      horizon_below: null,
      horizon_most: '60',
      parts: [
        {
          part: 'all',
          roles: [
            role({}),
            role({ key: 'nifty_100', index: 'nifty_100', funds: [] }),
            role({ key: 'flexi_cap', ranking: 'cost', categories: ['flexi_cap'], index: null, months: 60, optional: true, funds: [] }),
            role({ key: 'small_cap', ranking: 'cost', categories: ['small_cap'], index: null, months: 60, ter_at_or_below_median: true, median_ter_pct: '0.92' }),
          ],
        },
      ],
    },
  ],
}

function cost(overrides: Partial<SaleCost>): SaleCost {
  return { on: '2026-12-07', units: '100', locked_units: '0', tax: '0.00', tax_gap: null, load: '0.00', load_gap: null, profile_note: null, ...overrides }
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
    also: [],
    peer: { amfi_code: 3002, name: 'Some Flexi Cap Fund Direct', amc: 'Test AMC', category: 'flexi_cap', category_label: 'Flexi Cap', index: null },
    peer_ter_pct: '0.6',
    ter_gap_pct: '1',
    figures: {},
    when: { kind: 'now', on: '2026-12-07', wait_for: [], cost_of_staying: '161.00', saving: null },
    now: cost({ load: null, load_gap: 'No exit load is entered for this scheme, so its load is not known and is not counted.' }),
    legs: [],
    locks: [],
    gaps: [],
    cas: null,
    ...overrides,
  }
}

const ADVICE: Advice = {
  today: '2026-12-07',
  as_of: '2026-11-30',
  ter_month: '2026-11-01',
  cas_statement_date: null,
  cas_sales_may_be_missing: false,
  goals: [
    { bucket: 'emergency', horizon_years: null, horizon_assumed: false, horizon_set_on: null, years_left: null, amount: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
    { bucket: 'short', horizon_years: '2', horizon_assumed: true, horizon_set_on: null, years_left: '2', amount: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
    { bucket: 'medium', horizon_years: '5', horizon_assumed: false, horizon_set_on: '2025-12-07', years_left: '4', amount: null, equity_band_low_pct: '30', equity_band_high_pct: '40', updated_at: '2025-12-07T10:00:00+05:30' },
    { bucket: 'long', horizon_years: '10', horizon_assumed: true, horizon_set_on: null, years_left: '10', amount: null, equity_band_low_pct: null, equity_band_high_pct: null, updated_at: null },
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
      when: { kind: 'split', on: '2027-09-16', wait_for: ['long_term'], cost_of_staying: null, saving: '20.00' },
      now: cost({ tax: '22.00' }),
      legs: [cost({ units: '90' }), cost({ on: '2027-09-16', units: '10', tax: '2.00' })],
    }),
    held({
      fund: { amfi_code: 3031, name: 'Some Balanced Advantage Fund', amc: 'Test AMC', category: 'balanced_advantage', category_label: 'Balanced Advantage', index: null },
      also: ['not_judged'],
      when: { kind: 'tax_unknown', on: null, wait_for: [], cost_of_staying: null, saving: null },
      now: cost({ tax: null, tax_gap: 'This scheme’s tax class needs review.', load: null, load_gap: null }),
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
    renderApp('/mutual-funds', { readAuth: true })
    expect(await screen.findByRole('region', { name: 'Portfolio locked' })).toBeInTheDocument()
    expect(screen.queryByText('Some Flexi Cap Fund')).not.toBeInTheDocument()
  })

  it('shows each held fund with its verdict, reason, when and the cost of acting', async () => {
    stub()
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    const rows = table.getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)

    const flexi = within(rows[0]!)
    expect(flexi.getByText('Switch to direct')).toBeInTheDocument()
    expect(
      flexi.getByText('The regular plan pays a distributor 1.00% a year more than Some Flexi Cap Fund Direct, the direct plan of the same scheme on AMFI’s TER list.'),
    ).toBeInTheDocument()
    expect(flexi.getByText('Act now.')).toBeInTheDocument()
    expect(flexi.getByText('Stop any SIP or new money into this fund now.')).toBeInTheDocument()
    expect(flexi.getByText('Selling all 100 units free to sell on 7 Dec 2026: ₹0 tax, exit load not known.')).toBeInTheDocument()
    expect(flexi.getByText('Judged on NAVs to 30 Nov 2026 and TERs for Nov 2026.')).toBeInTheDocument()
    expect(within(flexi.getByRole('list', { name: 'What is missing' })).getByText(/No exit load is entered/)).toBeInTheDocument()
    expect(flexi.getByLabelText('Long term (assumed from its category)')).toHaveValue('')

    const sector = within(rows[1]!)
    expect(sector.getByText('Exit')).toBeInTheDocument()
    // One recent lot does not hold back the whole exit.
    expect(sector.getByText('Sell the oldest 90 units now, and the other 10 on 16 Sep 2027, when units at a gain have turned long-term and are taxed less.')).toBeInTheDocument()
    expect(sector.getByText('Selling the oldest 90 units on 7 Dec 2026: ₹0 tax, ₹0 exit load.')).toBeInTheDocument()
    expect(sector.getByText('Selling the other 10 units on 16 Sep 2027: ₹2 tax, ₹0 exit load.')).toBeInTheDocument()
    expect(sector.getByText('This saves about ₹20 in tax and exit load against selling every unit today.')).toBeInTheDocument()
    expect(sector.getByText('Selling all 100 units free to sell on 7 Dec 2026: ₹22 tax, ₹0 exit load.')).toBeInTheDocument()
    expect(screen.getByText(/Each sale’s tax counts the sales listed above it/)).toBeInTheDocument()

    const hybrid = within(rows[2]!)
    expect(hybrid.getByText('Whether the fund itself suits the goal is not judged yet.')).toBeInTheDocument()
    expect(hybrid.getByText('The tax of selling could not be worked out, so no day is given.')).toBeInTheDocument()
    expect(hybrid.getByText('This scheme’s tax class needs review.')).toBeInTheDocument()
  })

  it('withholds every sale on a fund the latest CAS did not confirm, and names the block and the statement', async () => {
    const blocked = 'The purchase on 10 Jan 2025 differs from the row an earlier statement stored.'
    stub({
      ...ADVICE,
      cas_statement_date: '2026-12-04',
      holdings: [
        held({
          verdict: 'withheld',
          reason: 'cas_not_reconciled',
          peer: null,
          peer_ter_pct: null,
          ter_gap_pct: null,
          when: { kind: 'nothing', on: null, wait_for: [], cost_of_staying: null, saving: null },
          now: null,
          cas: { state: 'blocked', statement_date: '2026-12-04', reasons: [blocked] },
        }),
        held({
          account_id: 5,
          fund: { amfi_code: 3011, name: 'Dear Nifty 50 Index Fund', amc: 'Test AMC', category: 'index_fund', category_label: 'Index Fund', index: 'nifty_50' },
          cas: { state: 'reconciled', statement_date: '2026-12-04', reasons: [] },
        }),
        held({ account_id: 6 }),
      ],
    })
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    expect(screen.getByText('Last CAS statement imported: to 4 Dec 2026.')).toBeInTheDocument()
    const [stale, confirmed, manual] = table.getAllByRole('row').slice(1).map((row) => within(row))

    expect(stale!.getByText('Withheld')).toBeInTheDocument()
    expect(
      stale!.getByText(
        `The CAS statement to 4 Dec 2026 could not import this fund in this folio, so its units here are what an earlier statement or your own entries left and may be out of date. No switch, sale or tax is worked out until a statement confirms its units. Why: ${blocked} Import a newer statement on Portfolio once it is put right.`,
      ),
    ).toBeInTheDocument()
    expect(stale!.getByText('Nothing to do until it can be judged.')).toBeInTheDocument()
    expect(stale!.queryByText(/Selling all/)).not.toBeInTheDocument()

    expect(confirmed!.getByText('Units match the CAS statement to 4 Dec 2026.')).toBeInTheDocument()
    expect(confirmed!.getByText(/Selling all 100 units/)).toBeInTheDocument()
    expect(manual!.queryByText(/CAS statement/)).not.toBeInTheDocument()
    expect(manual!.getByText('Act now.')).toBeInTheDocument()
  })

  it('says when no CAS statement is imported yet', async () => {
    stub()
    renderApp('/mutual-funds', { readAuth: true })
    expect(await screen.findByText('No CAS statement is imported yet, so every unit is as entered on Portfolio.')).toBeInTheDocument()
  })

  it('says how to add a fund when none is held', async () => {
    stub({ ...ADVICE, holdings: [] })
    renderApp('/mutual-funds', { readAuth: true })
    expect(await screen.findByText('No fund in a folio yet')).toBeInTheDocument()
  })

  it('keeps the shortlists when the verdicts fail', async () => {
    stub(json({ detail: 'boom' }, 500))
    renderApp('/mutual-funds', { readAuth: true })
    expect(await screen.findByText('The verdicts on your funds could not be worked out.')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Overnight funds' })).toBeInTheDocument()
  })

  it('moves a held fund to another goal', async () => {
    const calls = stub()
    renderApp('/mutual-funds', { readAuth: true })
    const [picker] = await screen.findAllByLabelText('Long term (assumed from its category)')
    await userEvent.selectOptions(picker!, 'short')
    await vi.waitFor(() => expect(calls.puts).toEqual([{ path: '/api/mutual-funds/holdings/4/3001/bucket', body: { bucket: 'short' } }]))
  })

  it('saves a goal and shows a refusal beside it', async () => {
    const calls = stub()
    renderApp('/mutual-funds', { readAuth: true })
    const form = within(await screen.findByRole('form', { name: 'Short term goal' }))
    expect(form.getByText('2 years (assumed)')).toBeInTheDocument()
    await userEvent.type(form.getByLabelText('Years until needed'), '4')
    await userEvent.click(form.getByRole('button', { name: 'Save' }))
    expect(await form.findByRole('alert')).toHaveTextContent('The short goal’s horizon is from 0.5 years and under 3 years.')
    expect(calls.puts[0]).toEqual({ path: '/api/mutual-funds/goals/short', body: { horizon_years: '4', amount: null } })
    expect(form.queryByLabelText(/Equity share/)).not.toBeInTheDocument()
    expect(form.getByLabelText('Years until needed')).toHaveAttribute('aria-invalid', 'true')
  })

  it('names the medium goal’s equity band as judgment and counts its years down', async () => {
    stub()
    renderApp('/mutual-funds', { readAuth: true })
    const form = within(await screen.findByRole('form', { name: 'Medium term goal' }))
    expect(form.getByText('5 years, set on 7 Dec 2025: 4 years left. Revisit it once a year.')).toBeInTheDocument()
    expect(form.getByText(/30% to 40% for 4 years left.*judgment, not evidence/)).toBeInTheDocument()
  })

  it('words the new verdicts: no twin, a growth twin, a pending destination, locks and the consolidation reasons', async () => {
    const elss = { amfi_code: 3071, name: 'Some Tax Saver Fund', amc: 'Test AMC', category: 'elss' as const, category_label: 'ELSS - Tax Saver', index: null }
    const top = { amfi_code: 3099, name: 'Top Liquid Fund', amc: 'Test AMC', category: 'liquid' as const, category_label: 'Liquid', index: null }
    stub({
      ...ADVICE,
      holdings: [
        held({ verdict: 'withheld', reason: 'no_direct_twin', peer: null, peer_ter_pct: null, when: { ...ADVICE.holdings[0]!.when, kind: 'nothing', cost_of_staying: null }, now: null }),
        held({ option: 'IDCW', also: ['twin_is_growth'] }),
        held({
          fund: { ...top, amfi_code: 3041, name: 'Laggard Liquid Fund' },
          plan: 'direct',
          verdict: 'replace_cheaper',
          reason: 'debt_bottom_quartile',
          peer: null,
          also: ['destination_pending'],
          figures: { return_1y: '6.10', return_3y: '6.00' },
          when: { ...ADVICE.holdings[0]!.when, kind: 'stop_new_money', cost_of_staying: null },
          now: null,
        }),
        held({
          fund: elss,
          plan: 'regular',
          verdict: 'keep',
          reason: 'elss_no_new_money',
          peer: null,
          when: { ...ADVICE.holdings[0]!.when, kind: 'stop_new_money', cost_of_staying: null },
          now: null,
          locks: [{ until: '2028-01-10', units: '100' }],
        }),
        held({
          fund: { ...top, amfi_code: 3042, name: 'Other Liquid Fund' },
          plan: 'direct',
          verdict: 'consolidate',
          reason: 'same_category_return',
          peer: top,
          figures: { return_1y: '6.50', peer_return_1y: '7.10' },
          when: { ...ADVICE.holdings[0]!.when, kind: 'stop_new_money', cost_of_staying: null },
          now: null,
        }),
      ],
    })
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    const [noTwin, payout, pending, tax, other] = table.getAllByRole('row').slice(1).map((row) => within(row))
    expect(noTwin!.getByText(/no live direct plan of the same scheme and option is found/)).toBeInTheDocument()
    expect(noTwin!.queryByText('Stop any SIP or new money into this fund now.')).not.toBeInTheDocument()
    expect(payout!.getByText(/Your plan pays out \(IDCW\). The direct plan named is the growth option/)).toBeInTheDocument()
    expect(pending!.getByText(/where to move it is pending/)).toBeInTheDocument()
    expect(pending!.getByText('Put no new money in, and sell once this goal’s list has a fund to move it to.')).toBeInTheDocument()
    expect(tax!.getByText(/you are on the new tax regime/)).toBeInTheDocument()
    expect(within(tax!.getByRole('list', { name: 'Locked units' })).getByText('100 units locked until 10 Jan 2028')).toBeInTheDocument()
    expect(other!.getByText(/Top Liquid Fund does the same job in this goal and earned more over 12 months \(7\.10% against 6\.50%\)/)).toBeInTheDocument()
  })

  it('says when two kept funds tie, and when a missing TER kept TERs out of it', async () => {
    const keeper = { amfi_code: 3002, name: 'A Flexi Cap Fund', amc: 'Test AMC', category: 'flexi_cap' as const, category_label: 'Flexi Cap', index: null }
    const stopped = { ...ADVICE.holdings[0]!.when, kind: 'stop_new_money' as const, cost_of_staying: null }
    stub({
      ...ADVICE,
      holdings: [
        held({ plan: 'direct', verdict: 'consolidate', reason: 'same_category_tie', peer: keeper, when: stopped, now: null }),
        held({ plan: 'direct', verdict: 'consolidate', reason: 'same_category_no_ter', peer: keeper, when: stopped, now: null }),
      ],
    })
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    const [tie, noTer] = table.getAllByRole('row').slice(1).map((row) => within(row))
    expect(tie!.getByText(/nothing compared tells them apart: the holdings are the same size/)).toBeInTheDocument()
    expect(tie!.queryByText(/is the larger holding/)).not.toBeInTheDocument()
    expect(noTer!.getByText(/is the larger holding. A fund of this kind in the goal has no TER on file, so TERs are not compared/)).toBeInTheDocument()
  })

  it('says what fell by waiting, never calls the allowance tax-free, and qualifies tax a blocked statement may miss', async () => {
    stub({
      ...ADVICE,
      cas_statement_date: '2026-12-04',
      cas_sales_may_be_missing: true,
      holdings: [
        held({
          verdict: 'replace_cheaper',
          reason: 'index_dearer',
          when: { kind: 'after', on: '2027-04-01', wait_for: ['allowance'], cost_of_staying: null, saving: '9000.00' },
          now: cost({ tax: '9000.00', locked_units: '40' }),
          legs: [cost({ on: '2027-04-01', tax: '0.00' })],
        }),
        held({
          account_id: 7,
          verdict: 'exit_misfit',
          reason: 'sectoral_thematic',
          when: { kind: 'after', on: '2027-01-10', wait_for: ['exit_load'], cost_of_staying: null, saving: '50.00' },
          now: cost({ load: '50.00' }),
          legs: [cost({ on: '2027-01-10' })],
        }),
      ],
    })
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    const [april, load] = table.getAllByRole('row').slice(1).map((row) => within(row))
    expect(april!.getByText('Sell on 1 Apr 2027, when next financial year’s allowance covers part of the gain, and put no new money in until then.')).toBeInTheDocument()
    expect(april!.getByText('Selling all 100 units free to sell on 1 Apr 2027: ₹0 tax, ₹0 exit load.')).toBeInTheDocument()
    expect(april!.getByText('This saves about ₹9,000 in tax and exit load against selling every unit today.')).toBeInTheDocument()
    expect(april!.getByText('40 locked units are left out: they cannot be sold yet.')).toBeInTheDocument()
    expect(load!.getByText('Sell on 10 Jan 2027, when less exit load is due, and put no new money in until then.')).toBeInTheDocument()
    expect(table.queryByText(/tax-free/)).not.toBeInTheDocument()
    expect(screen.getByText(/The latest CAS statement blocked a scheme, so any sale of it this financial year may be missing/)).toBeInTheDocument()
  })

  it('names what a statement says of a fund it does not confirm', async () => {
    stub({
      ...ADVICE,
      cas_statement_date: '2026-12-04',
      holdings: (['unlisted', 'changed', 'not_recorded'] as const).map((state, i) =>
        held({
          account_id: 10 + i,
          verdict: 'withheld',
          reason: 'cas_not_reconciled',
          when: { kind: 'nothing', on: null, wait_for: [], cost_of_staying: null, saving: null },
          now: null,
          cas: { state, statement_date: '2026-12-04', reasons: [] },
        }),
      ),
    })
    renderApp('/mutual-funds', { readAuth: true })
    const table = within(await screen.findByRole('table', { name: 'Your funds' }))
    expect(table.getByText(/does not list this fund in this folio, so the registrar shows no units of it there\..*enter the redemption or delete its rows on Portfolio/)).toBeInTheDocument()
    expect(table.getByText(/confirmed other units for its last day than the ledger now holds/)).toBeInTheDocument()
    expect(table.getByText(/was imported before the app recorded which funds each statement confirms\..*Import the statement again on Portfolio\./)).toBeInTheDocument()
    expect(screen.queryByText(/may be missing from your realised gains/)).not.toBeInTheDocument()
  })

  it('lists funds per goal with why they passed and what was left out', async () => {
    stub()
    renderApp('/mutual-funds?goal=long', { readAuth: true })
    expect(await screen.findByText('Returns are to 30 Nov 2026; TERs are AMFI’s for Nov 2026.')).toBeInTheDocument()
    const goals = within(screen.getByRole('navigation', { name: 'Goals' }))
    expect(goals.getByRole('link', { name: 'Long term' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByText(/Money not needed for 7 years or more/)).toBeInTheDocument()

    const nifty = roleSection('Nifty 50 index funds')
    const rows = nifty.getAllByRole('row').slice(1)
    expect(rows.map((row) => within(row).getAllByRole('cell')[0]!.textContent)).toEqual(['Navi Nifty 50 Index FundAMFI 1', 'Kotak Nifty 50 Index FundAMFI 2'])
    expect(nifty.getByText(/cost explains most of the gap between them, though each tracks the index a little differently/)).toBeInTheDocument()
    expect(screen.getByText(/lists are alternatives for one core index fund/)).toBeInTheDocument()
    expect(roleSection('Flexi cap funds (optional)').getByText(/At most one fund of this kind/)).toBeInTheDocument()
    expect(nifty.getByText('26 candidates, 19 passed. Left out: 7 too young, or their history is not stored yet. 7 of them wait for data rather than failing a test.')).toBeInTheDocument()

    const small = roleSection('Small cap funds')
    expect(small.getByText(/They are not predictive/)).toBeInTheDocument()
    expect(nifty.queryByText(/They are not predictive/)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Not judged yet' })).toBeInTheDocument()
  })

  it('shows arbitrage funds that wait for a tax class', async () => {
    stub()
    renderApp('/mutual-funds?goal=short', { readAuth: true })
    await screen.findByRole('heading', { name: 'Arbitrage funds' })
    const arbitrage = roleSection('Arbitrage funds')
    expect(arbitrage.getByText('No fund passes every test yet.')).toBeInTheDocument()
    expect(arbitrage.getByText(/wait for your tax class/)).toBeInTheDocument()
    expect(arbitrage.getByText('Sundaram Arbitrage Fund · TER 0.30%')).toBeInTheDocument()
  })
})
