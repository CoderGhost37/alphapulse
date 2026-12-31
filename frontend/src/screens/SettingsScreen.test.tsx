import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Etf } from '../api/instruments'
import type { SchemeClass, SchemeClassPage, TaxProfile, TaxRule } from '../api/tax'
import type { ExitLoad } from '../api/exitLoads'
import type { AlertChannels } from '../api/suggestions'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

const PROFILE: TaxProfile = {
  residency: 'resident',
  regime: 'new',
  financial_year: 2026,
  slab_percent: '25',
  surcharge_percent: '0',
  cess_percent: '4',
  realised_stcg_equity: '0.00',
  realised_ltcg_equity: '0.00',
  realised_stcg_slab: '0.00',
  realised_ltcg_other: '0.00',
  short_term_loss_carried: '0.00',
  long_term_loss_carried: '0.00',
  updated_at: '2026-11-20T21:55:48+05:30',
}

function rule(overrides: Partial<TaxRule>): TaxRule {
  return {
    code: 'listed_equity_share.stcg.2024-07-23',
    asset_class: 'listed_equity_share',
    term: 'short',
    long_term_after_months: 12,
    rate_kind: 'percent',
    rate_percent: '20',
    indexation: false,
    exemption: null,
    transfer_from: '2024-07-23',
    transfer_before: null,
    acquired_from: null,
    acquired_before: null,
    section: '111A of the Income-tax Act, 1961; 196 of the Income-tax Act, 2025 from 1 Apr 2026',
    note: null,
    sources: [
      {
        url: 'https://www.pib.gov.in/PressReleasePage.aspx?PRID=2036604',
        passage: '[Q6] Rate for short-term STT paid listed equity ... has increased from 15 to 20%.',
      },
    ],
    status: 'verified',
    verified_on: '2026-11-20',
    review_reason: null,
    recheck_due_since: null,
    ...overrides,
  }
}

const RULES: TaxRule[] = [
  rule({}),
  rule({
    code: 'listed_equity_share.ltcg.2024-04-01',
    term: 'long',
    rate_percent: '10',
    exemption: '125000.00',
    transfer_from: '2024-04-01',
    transfer_before: '2024-07-23',
    section: '112A of the Income-tax Act, 1961',
    recheck_due_since: '2027-04-01',
  }),
  rule({
    code: 'gold_silver_etf.2023-04-01',
    asset_class: 'gold_silver_etf',
    term: null,
    long_term_after_months: null,
    rate_kind: null,
    rate_percent: null,
    transfer_from: '2023-04-01',
    transfer_before: '2025-04-01',
    section: '50AA, or 112',
    status: 'needs_review',
    verified_on: null,
    review_reason: 'AMFI lists Gold ETFs among specified funds for FY 2024-25.',
  }),
]

function scheme(overrides: Partial<SchemeClass>): SchemeClass {
  return {
    amfi_code: 120503,
    name: 'Axis ELSS Tax Saver Fund - Direct Plan - Growth',
    amc: 'Axis Mutual Fund',
    plan: 'direct',
    option: 'Growth',
    basis: 'Equity Scheme - ELSS',
    derived_class: 'equity_oriented_fund',
    derived_reason: 'An equity scheme.',
    lock_in_months: 36,
    override_class: null,
    override_reason: null,
    overridden_at: null,
    tax_class: 'equity_oriented_fund',
    ...overrides,
  }
}

const SCHEMES: SchemeClassPage = {
  counts: [
    { tax_class: 'equity_oriented_fund', count: 4213 },
    { tax_class: 'specified_debt_fund', count: 4018 },
    { tax_class: 'other_fund_listed', count: 0 },
    { tax_class: 'other_fund_unlisted', count: 0 },
    { tax_class: 'gold_silver_etf', count: 0 },
    { tax_class: 'needs_review', count: 6202 },
  ],
  unclassified: 0,
  schemes: [
    scheme({}),
    scheme({
      amfi_code: 140088,
      name: 'Some Gold ETF',
      basis: 'Exchange Traded Funds (ETFs) - Gold ETF',
      derived_class: 'needs_review',
      derived_reason: 'Gold: the plan leaves gold to review.',
      lock_in_months: null,
      tax_class: 'needs_review',
    }),
  ],
  next_after: 140088,
}

function etf(overrides: Partial<Etf>): Etf {
  return {
    isin: 'INF204KB17I5',
    symbol: 'GOLDBEES',
    name: 'NIP IND ETF GOLD BEES',
    listed: true,
    asset_class: null,
    tracked_at: null,
    bars: null,
    ...overrides,
  }
}

const ETFS: Etf[] = [
  etf({
    asset_class: 'gold',
    tracked_at: '2026-11-21T01:10:00+05:30',
    bars: { sessions: 4615, first_day: '2007-03-08', last_day: '2026-11-20' },
  }),
  etf({ isin: 'INF204KC1402', symbol: 'SILVERBEES', name: 'NIPPONAMC - NETFSILVER' }),
  etf({ isin: 'INF204KB14I2', symbol: 'NIFTYBEES', name: 'NIP IND ETF NIFTY BEES' }),
]

const EXIT_LOADS: ExitLoad[] = [
  {
    amfi_code: 122639,
    name: 'Parag Parikh Flexi Cap Fund - Direct Plan - Growth',
    amc: 'PPFAS Mutual Fund',
    plan: 'direct',
    option: 'Growth',
    not_entered: null,
    schedule: {
      unit: 'days',
      tiers: [
        { within: 365, load_percent: '2.0000' },
        { within: 730, load_percent: '1.0000' },
      ],
      document_url: 'https://amc.ppfas.com/sid.pdf',
      checked_on: '2026-11-21',
      note: '10% of units free',
      summary: '2% within 365 days; 1% within 730 days; nil after 730 days.',
      updated_at: '2026-11-21T05:00:00+05:30',
    },
  },
]

type Handler = (request: Request) => Response | Promise<Response>

const CHANNELS: AlertChannels[] = [
  { alert: 'stop_met', telegram: true, grok_bot: true },
  { alert: 'drop_out_risk', telegram: true, grok_bot: true },
  { alert: 'big_move', telegram: true, grok_bot: true },
  { alert: 'buy_blocked', telegram: true, grok_bot: true },
]

function fakeApi(overrides: Record<string, Handler> = {}) {
  const routes: Record<string, Handler> = {
    'GET /api/tax/profile': () => json(PROFILE),
    'GET /api/tax/rules': () => json({ rules: RULES, seeded: 32 }),
    'GET /api/tax/schemes': () => json(SCHEMES),
    'GET /api/instruments/etfs': () => json(ETFS),
    'GET /api/exit-loads': () => json(EXIT_LOADS),
    'GET /api/suggestions/alert-channels': () => json(CHANNELS),
    ...overrides,
  }
  const fetchMock = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname
    const handler = routes[`${request.method} ${path}`]
    if (!handler) throw new Error(`unexpected ${request.method} ${request.url}`)
    return handler(request)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

async function card(name: string) {
  return within(await screen.findByRole('region', { name }))
}

describe('Settings tax profile', () => {
  it('shows the saved profile and saves a change', async () => {
    let body: unknown
    fakeApi({
      'PUT /api/tax/profile': async (request) => {
        body = await request.json()
        return json({ ...PROFILE, slab_percent: '30', realised_ltcg_equity: '40000.00' })
      },
    })
    renderApp('/settings')
    const profile = await card('Tax profile')

    expect(
      await profile.findByText('Resident individual, new regime, slab 25%, surcharge 0%, cess 4%.'),
    ).toBeInTheDocument()
    expect(profile.getByText('No gains realised in FY 2026-27; no losses carried forward.')).toBeInTheDocument()

    const form = within(profile.getByRole('form', { name: 'Tax profile' }))
    await userEvent.clear(form.getByLabelText('Slab rate, %'))
    await userEvent.type(form.getByLabelText('Slab rate, %'), '30')
    await userEvent.clear(form.getByLabelText('Long-term, equity (112A), ₹'))
    await userEvent.type(form.getByLabelText('Long-term, equity (112A), ₹'), '40000')
    await userEvent.click(form.getByRole('button', { name: 'Save profile' }))

    expect(await profile.findByText('Tax profile saved.')).toBeInTheDocument()
    expect(body).toEqual({
      ...Object.fromEntries(Object.entries(PROFILE).filter(([key]) => key !== 'updated_at')),
      slab_percent: '30',
      realised_ltcg_equity: '40000',
    })
    expect(await profile.findByText(/slab 30%/)).toBeInTheDocument()
    expect(profile.getByText(/Long-term, equity \(112A\) ₹40,000\.00/)).toBeInTheDocument()
  })

  it('shows why a profile was refused', async () => {
    fakeApi({
      'PUT /api/tax/profile': () =>
        json({ detail: 'slab_percent must be a percent from 0 to 100 with at most 2 decimal places' }, 422),
    })
    renderApp('/settings')
    const profile = await card('Tax profile')
    const form = within(await profile.findByRole('form', { name: 'Tax profile' }))

    await userEvent.clear(form.getByLabelText('Slab rate, %'))
    await userEvent.type(form.getByLabelText('Slab rate, %'), '101')
    await userEvent.click(form.getByRole('button', { name: 'Save profile' }))

    expect(await form.findByRole('alert')).toHaveTextContent('slab_percent must be a percent from 0 to 100')
  })
})

describe('Settings tax rules', () => {
  it('lists every rule with its rate, period, dates, section, source and state', async () => {
    fakeApi()
    renderApp('/settings')
    const rules = await card('Tax rules')

    expect(await rules.findByText('3 rules, 2 verified and 1 needing review.')).toBeInTheDocument()
    const shares = within(rules.getByRole('region', { name: 'Listed equity shares' }))
    const items = Array.from(shares.getByRole('list', { name: 'Listed equity shares rules' }).children) as HTMLElement[]
    expect(items).toHaveLength(2)
    const stcg = within(items[0]!)
    expect(stcg.getByText('Short-term at 20%')).toBeInTheDocument()
    expect(stcg.getByText('Long-term when held more than 12 months. Transfers from 23 Jul 2024.')).toBeInTheDocument()
    expect(stcg.getByText(/^Section 111A of the Income-tax Act, 1961; 196/)).toBeInTheDocument()
    expect(stcg.getByText('Verified 20 Nov 2026')).toBeInTheDocument()
    expect(stcg.getByRole('link', { name: 'pib.gov.in' })).toHaveAttribute(
      'href',
      'https://www.pib.gov.in/PressReleasePage.aspx?PRID=2036604',
    )
    const ltcg = within(items[1]!)
    expect(ltcg.getByText('Long-term at 10%, on gains above ₹1,25,000.00 a year')).toBeInTheDocument()
    expect(ltcg.getByText(/Transfers from 1 Apr 2024 to 22 Jul 2024\./)).toBeInTheDocument()
    expect(ltcg.getByText('Re-check due since 1 Apr 2027')).toBeInTheDocument()

    const gold = within(rules.getByRole('region', { name: 'Gold and silver ETFs' }))
    expect(gold.getByText('Treatment not settled')).toBeInTheDocument()
    expect(gold.getByText('Needs review')).toBeInTheDocument()
    expect(gold.getByText('AMFI lists Gold ETFs among specified funds for FY 2024-25.')).toBeInTheDocument()
  })

  it('says how to seed the rules when none are stored', async () => {
    fakeApi({ 'GET /api/tax/rules': () => json({ rules: [], seeded: 32 }) })
    renderApp('/settings')
    const rules = await card('Tax rules')

    expect(await rules.findByText(/No tax rules are stored yet\. Run/)).toHaveTextContent(
      'Run alphapulse tax seed-rules to write the 32 rules.',
    )
  })
})

describe('Settings scheme tax classes', () => {
  it('counts schemes per class, filters by class and pages', async () => {
    const fetchMock = fakeApi()
    renderApp('/settings')
    const schemes = await card('Scheme tax classes')

    const counts = within(await schemes.findByRole('list', { name: 'Schemes per class' }))
    expect(counts.getByText('Needs review').nextSibling).toHaveTextContent('6,202')
    const table = within(schemes.getByRole('region', { name: 'Schemes and their tax class' }))
    expect(table.getByText(/Equity-oriented fund\. Locked in for 36 months after allotment\./)).toBeInTheDocument()

    await userEvent.selectOptions(schemes.getByLabelText('Show'), 'needs_review')
    await userEvent.click(schemes.getByRole('button', { name: 'Next' }))

    await waitFor(() => {
      const queries = fetchMock.mock.calls.map(([request]) => new URL(request.url).search)
      expect(queries).toContain('?class=needs_review&limit=50')
      expect(queries).toContain('?class=needs_review&after=140088&limit=50')
    })
  })

  it('shows each scheme in one row that reads on its own, with its plan, option, code and category', async () => {
    fakeApi()
    renderApp('/settings')
    const schemes = await card('Scheme tax classes')

    const table = within(await schemes.findByRole('table', { name: 'Schemes and their tax class' }))
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual(['Scheme', 'Tax class', ''])
    const [, elss, gold] = table.getAllByRole('row')
    const cells = within(elss!).getAllByRole('cell')
    expect(cells[0]).toHaveTextContent(
      'Axis ELSS Tax Saver Fund - Direct Plan - GrowthDirect plan, Growth. AMFI code 120503. SEBI category: Equity Scheme - ELSS.',
    )
    expect(cells[1]).toHaveTextContent('Equity-oriented fund. Locked in for 36 months after allotment.')
    expect(within(gold!).getAllByRole('cell')[0]).toHaveTextContent(
      'AMFI code 140088. SEBI category: Exchange Traded Funds (ETFs) - Gold ETF.',
    )
  })

  it('sets a class by hand with a reason', async () => {
    let body: unknown
    fakeApi({
      'PUT /api/tax/schemes/140088/class': async (request) => {
        body = await request.json()
        return json(scheme({ amfi_code: 140088, tax_class: 'gold_silver_etf' }))
      },
    })
    renderApp('/settings')
    const schemes = await card('Scheme tax classes')

    await userEvent.click(await schemes.findByRole('button', { name: 'Set the class of Some Gold ETF' }))
    const sheet = within(await screen.findByRole('form', { name: 'Tax class of Some Gold ETF' }))
    await userEvent.selectOptions(sheet.getByLabelText('Tax class'), 'gold_silver_etf')
    await userEvent.type(sheet.getByLabelText('Reason'), 'Held in demat as a gold ETF.')
    await userEvent.click(sheet.getByRole('button', { name: 'Save class' }))

    await waitFor(() => expect(body).toEqual({ tax_class: 'gold_silver_etf', reason: 'Held in demat as a gold ETF.' }))
  })
})

describe('Settings gold and silver ETFs', () => {
  it('lists the tracked ETFs with their class and bars', async () => {
    fakeApi()
    renderApp('/settings')
    const etfs = await card('Gold and silver ETFs')

    const table = within(await etfs.findByRole('table', { name: 'Tracked ETFs' }))
    const row = within(table.getByRole('row', { name: /GOLDBEES/ }))
    expect(row.getByText('Gold')).toBeInTheDocument()
    expect(row.getByText('4,615 sessions, 8 Mar 2007 to 20 Nov 2026')).toBeInTheDocument()
    expect(table.queryByText('SILVERBEES')).not.toBeInTheDocument()
  })

  it('tracks a fund unit only once a class is chosen', async () => {
    let body: unknown
    fakeApi({
      'PUT /api/instruments/INF204KC1402/tracking': async (request) => {
        body = await request.json()
        return json(etf({ isin: 'INF204KC1402', symbol: 'SILVERBEES', asset_class: 'silver', tracked_at: '2026-11-21T01:20:00+05:30' }))
      },
    })
    const user = userEvent.setup()
    renderApp('/settings')
    const etfs = await card('Gold and silver ETFs')
    const form = within(await etfs.findByRole('form', { name: 'Track an ETF' }))

    await user.type(form.getByRole('searchbox', { name: 'Symbol or name of a listed fund unit' }), 'bees')
    const matches = within(form.getByRole('list', { name: 'Matching fund units' }))
    expect(matches.queryByRole('button', { name: /GOLD BEES/ })).not.toBeInTheDocument()
    await user.click(matches.getByRole('button', { name: /NETFSILVER/ }))
    expect(form.getByRole('button', { name: 'Track ETF' })).toBeDisabled()
    await user.selectOptions(form.getByRole('combobox', { name: 'What it holds' }), 'silver')
    await user.click(form.getByRole('button', { name: 'Track ETF' }))

    await waitFor(() => expect(body).toEqual({ asset_class: 'silver' }))
    expect(
      await form.findByText('SILVERBEES is tracked as a silver ETF. Bars arrive with the next daily bars run.'),
    ).toBeInTheDocument()
  })

  it('untracks an ETF', async () => {
    const fetchMock = fakeApi({
      'DELETE /api/instruments/INF204KB17I5/tracking': () => json(etf({ asset_class: 'gold' })),
    })
    const user = userEvent.setup()
    renderApp('/settings')
    const etfs = await card('Gold and silver ETFs')

    await user.click(await etfs.findByRole('button', { name: 'Untrack GOLDBEES' }))

    await waitFor(() =>
      expect(fetchMock.mock.calls.map(([request]) => `${request.method} ${new URL(request.url).pathname}`)).toContain(
        'DELETE /api/instruments/INF204KB17I5/tracking',
      ),
    )
  })
})

describe('Settings exit loads', () => {
  it('lists each exit load entered with its document, linking to the scheme sheet', async () => {
    fakeApi()
    renderApp('/settings')

    const loads = await card('Exit loads')
    const table = within(await loads.findByRole('table', { name: 'Exit loads entered' }))
    expect(table.getByRole('link', { name: EXIT_LOADS[0]!.name })).toHaveAttribute('href', '/funds/122639')
    expect(table.getByText('2% within 365 days; 1% within 730 days; nil after 730 days.')).toBeInTheDocument()
    expect(table.getByText('Note, not computed: 10% of units free')).toBeInTheDocument()
    expect(table.getByRole('link', { name: 'Scheme document' })).toHaveAttribute('href', 'https://amc.ppfas.com/sid.pdf')
  })

  it('says how to enter one when none is entered', async () => {
    fakeApi({ 'GET /api/exit-loads': () => json([]) })
    renderApp('/settings')

    const loads = await card('Exit loads')
    expect(await loads.findByText(/No exit load is entered yet/)).toBeInTheDocument()
    expect(loads.getByRole('link', { name: 'Funds' })).toHaveAttribute('href', '/funds')
  })
})

describe('Settings parts not built', () => {
  it('shows no placeholder card or build item number', async () => {
    fakeApi()
    renderApp('/settings')
    await card('Tax profile')
    expect(screen.queryByText('Not available yet')).not.toBeInTheDocument()
    expect(screen.queryByText(/^Item \d+$/)).not.toBeInTheDocument()
    for (const title of ['Indicator defaults', 'Channels', 'Tokens']) expect(screen.queryByRole('region', { name: title })).not.toBeInTheDocument()
  })
})

describe('Settings alert channels', () => {
  it('shows the choices as saved when another tab changed one meanwhile', async () => {
    fakeApi({
      'PUT /api/suggestions/alert-channels': () => json(CHANNELS.map((row) => (row.alert === 'big_move' ? { ...row, telegram: false, grok_bot: false } : row))),
    })
    renderApp('/settings')
    const channels = await card('Alert channels')
    await userEvent.click(await channels.findByRole('checkbox', { name: /^Telegram: Big move/ }))
    await waitFor(() => expect(channels.getByRole('checkbox', { name: /^Grok Bot: Big move/ })).not.toBeChecked())
  })

  it('turns one channel off for one alert type', async () => {
    let body: unknown
    fakeApi({
      'PUT /api/suggestions/alert-channels': async (request) => {
        body = await request.json()
        return json(CHANNELS.map((row) => (row.alert === 'big_move' ? { ...row, telegram: false } : row)))
      },
    })
    renderApp('/settings')
    const channels = await card('Alert channels')
    const box = await channels.findByRole('checkbox', { name: /^Telegram: Big move/ })

    expect(box).toBeChecked()
    await userEvent.click(box)

    await waitFor(() => expect(channels.getByRole('checkbox', { name: /^Telegram: Big move/ })).not.toBeChecked())
    expect(body).toEqual({ channels: [{ alert: 'big_move', telegram: false }] })
    expect(channels.getByRole('checkbox', { name: /^Grok Bot: Big move/ })).toBeChecked()
  })
})
