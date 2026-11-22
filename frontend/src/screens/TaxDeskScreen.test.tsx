import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Holdings } from '../api/holdings'
import type { Bucket, Preview, PreviewLot, Realised, YearTax, YearView } from '../api/taxDesk'
import { renderApp } from '../test/renderApp'

const XIRR = { percent: null, reason: 'Not needed here.', flows: [], npv_residual: null }
const TOTALS = { invested: '10000.0000', value: '12500.0000', priced_invested: '10000.0000', gain: '2500.0000', gain_percent: '25.0000', unpriced: 0, xirr: XIRR, day_change: null, day_change_percent: null, day_change_counted: 0, day_change_left_out: 0, income: '0.0000', income_tds: '0.0000', without_lots: 0, without_lots_value: '0.0000', without_lots_unpriced: 0 }

const HOLDINGS: Holdings = {
  as_of: '2026-11-20',
  totals: TOTALS,
  accounts: [
    {
      account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
      totals: TOTALS,
      without_lots: [],
      holdings: [
        {
          key: 'INE009A01021',
          isin: 'INE009A01021',
          amfi_code: null,
          symbol: 'INFY',
          name: 'Infosys Ltd',
          asset_class: 'equity',
          quantity: '50',
          cost: '100000.0000',
          fees: '0.0000',
          invested: '100000.0000',
          price: { kind: 'close', value: '2400.00000000', day: '2026-11-19', stale: null },
          missing_price: null,
          value: '120000.0000',
          gain: '20000.0000',
          gain_percent: '20.0000',
          weight: '100.0000',
          realised_gain: '0.0000',
          income: '0.0000',
          income_tds: '0.0000',
          payouts: 0,
          open_lots: 1,
          xirr: XIRR,
          issues: [],
          day_change: null,
          day_change_missing: null,
          class_confirmed: null,
          pending_actions: [],
          reconciliation: null,
        },
      ],
    },
  ],
}

const RULE: Bucket['rule'] = {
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
  sources: [{ url: 'https://incometaxindia.gov.in/Pages/faqs.aspx', passage: '[Q6] Rate for short-term STT paid listed equity has increased from 15 to 20%.' }],
  status: 'verified',
  verified_on: '2026-11-20',
  review_reason: null,
  recheck_due_since: null,
}

const LOT: PreviewLot = {
  origin: 'Buy on 20 Nov 2025 (transaction 1)',
  acquired_on: '2025-11-20',
  sold_on: '2026-11-20',
  quantity: '50',
  proceeds: '120000.0000',
  sale_fees: '0.0000',
  cost: '100000.0000',
  acquisition_fees: '0.0000',
  exit_load: '0',
  gain: '20000.0000',
  stt_paid: true,
  term: { term: 'short', rule_code: RULE.code, long_term_from: '2026-11-21', reason: null, recheck_due: false },
  tax: 'estimated',
  cannot_estimate: null,
  months_held: 12,
  days_held: 365,
  days_to_long_term: 1,
  locked_until: null,
  locked: false,
  load: null,
}

const ESTIMATE: Preview['estimate'] = {
  buckets: [
    { rule: RULE, parts: 1, net_gain: '20000.0000', exemption: null, taxable: '20000.0000', rate_percent: '20', rate_from: 'rule', tax: '4000.0000' },
  ],
  cannot_estimate: [],
  complete: true,
  tax: '4000.0000',
  surcharge_percent: '0',
  surcharge: '0.0000',
  cess_percent: '4',
  cess: '160.0000',
  covered_total: '4160.0000',
  total: '4160.0000',
}

const NO_TAX: YearTax = {
  losses: [],
  steps: [],
  charges: [],
  cannot_estimate: [],
  complete: true,
  tax: '0.0000',
  surcharge: '0.0000',
  cess: '0.0000',
  total: '0.0000',
  short_carried_forward: '0.0000',
  long_carried_forward: '0.0000',
}

const STCG_111A = { term: 'short' as const, rate_percent: '20', rate_from: 'rule' as const, exemption: null, section: '111A of the Income-tax Act, 1961; 196 of the Income-tax Act, 2025 from 1 Apr 2026' }

const SET_OFF_RULE: YearView['rules'][number] = {
  code: 'set_off.short_term',
  says: 'A short-term capital loss is set off against the year’s gain on any other capital asset, short-term or long-term.',
  section: '108(2)(a) of the Income-tax Act, 2025',
  status: 'verified',
  verified_on: '2026-11-21',
  note: null,
  sources: [{ url: 'https://egazette.gov.in/WriteReadData/2025/265620.pdf', passage: '108. (2) (a) any short-term capital asset is a loss, such loss shall be set off against the income, computed in respect of any other capital asset for that year;' }],
}

const YEAR: YearView = {
  financial_year: 2026,
  profile_note: null,
  short_carried_in: '0',
  long_carried_in: '0',
  items: [{ source: 'sale', what: 'INFY: Buy on 1 Jun 2026 (transaction 1)', gain: '20000.0000', charge: STCG_111A, cannot_estimate: null }],
  without_sale: NO_TAX,
  with_sale: {
    ...NO_TAX,
    charges: [{ charge: STCG_111A, gains: '20000.0000', netted: '0', set_off: '0', remaining: '20000.0000', exemption_used: '0', taxable: '20000.0000', tax: '4000.0000' }],
    tax: '4000.0000',
    cess: '160.0000',
    total: '4160.0000',
  },
  sale_tax: '4160.0000',
  short_carry_added: '0.0000',
  long_carry_added: '0.0000',
  cannot_estimate: [],
  rules: [SET_OFF_RULE],
}

const PREVIEW: Preview = {
  as_of: '2026-11-20',
  sale_date: '2026-11-20',
  financial_year: 2026,
  account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
  key: 'INE009A01021',
  isin: 'INE009A01021',
  amfi_code: null,
  symbol: 'INFY',
  name: 'Infosys Ltd',
  tax_asset_class: 'listed_equity_share',
  tax_class_reason: null,
  quantity: '50',
  held: '50',
  price: { value: '2400.00000000', source: 'close', day: '2026-11-19', stale: null },
  proceeds: '120000.0000',
  lots: [LOT],
  totals: [{ term: 'short', quantity: '50', proceeds: '120000.0000', cost: '100000.0000', gain: '20000.0000', parts: 1 }],
  locked_quantity: '0',
  locked_note: null,
  estimate: ESTIMATE,
  exemption: { financial_year: 2026, from_profile: '0.0000', profile_note: null, from_sells: '0', sells: 0, used: '0', unknown: null },
  year: YEAR,
  waiting: [{ on: '2026-11-21', days: 1, lots: [LOT.origin], total_now: '4160.0000', total_then: '0.0000', change: '-4160.0000', reason: null }],
  price_note: 'The price is held constant; prices move.',
  exit_load: null,
  exit_load_note: null,
  exit_load_total: '0',
  exit_load_sources: [],
  exit_load_sources_read_on: '2026-11-21',
  proceeds_after_load: '120000.0000',
  load_waiting: [],
  profile: { financial_year: 2026, slab_percent: '25', surcharge_percent: '0', cess_percent: '4', realised_ltcg_equity: '0.0000', updated_at: '2026-11-20T10:00:00+05:30' },
  disclaimer: 'An estimate from the stored, verified rules and your tax profile, not tax advice.',
}

const REVIEW_REASON = 'Rule other_fund_unlisted.from-2023.2023-04-01 needs review: missing the scheme\'s annual average share in domestic equity for the year of the sale.'

const CANNOT: Preview = {
  ...PREVIEW,
  symbol: 'GOLDBEES',
  name: 'Nippon India ETF Gold BeES',
  tax_asset_class: 'gold_silver_etf',
  lots: [{ ...LOT, term: { term: null, rule_code: null, long_term_from: null, reason: REVIEW_REASON, recheck_due: false }, tax: 'cannot_estimate', cannot_estimate: REVIEW_REASON, days_to_long_term: null }],
  totals: [{ term: null, quantity: '50', proceeds: '120000.0000', cost: '100000.0000', gain: '20000.0000', parts: 1 }],
  estimate: { ...ESTIMATE, buckets: [], cannot_estimate: [REVIEW_REASON], complete: false, tax: '0.0000', cess: '0.0000', covered_total: '0.0000', total: null },
  year: {
    ...YEAR,
    items: [{ ...YEAR.items[0]!, charge: null, cannot_estimate: REVIEW_REASON }],
    with_sale: { ...NO_TAX, cannot_estimate: [REVIEW_REASON], complete: false, total: null },
    sale_tax: null,
    cannot_estimate: [REVIEW_REASON],
  },
  waiting: [],
}

const REALISED: Realised = {
  financial_year: 2026,
  start: '2026-04-01',
  before: '2027-04-01',
  years: [2024, 2025, 2026],
  parts: [
    {
      ...LOT,
      sold_on: '2026-09-01',
      quantity: '4',
      gain: '1192.0000',
      sale_transaction_id: 7,
      account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
      key: 'INE009A01021',
      name: 'Infosys Ltd',
      symbol: 'INFY',
      tax_asset_class: 'listed_equity_share',
      section: STCG_111A.section,
    },
  ],
  groups: [{ tax_asset_class: 'listed_equity_share', term: 'short', gain: '1192.0000', parts: 1 }],
  estimate: { ...ESTIMATE, total: '247.9360', covered_total: '247.9360' },
  exemption: { financial_year: 2026, from_profile: '0.0000', profile_note: null, from_sells: '0', sells: 0, used: '0', unknown: null },
  year: {
    profile_note: null,
    short_carried_in: '0.0000',
    long_carried_in: '0.0000',
    profile_items: [],
    tax: {
      ...NO_TAX,
      charges: [{ charge: STCG_111A, gains: '1192.0000', netted: '0.0000', set_off: '0.0000', remaining: '1192.0000', exemption_used: '0.0000', taxable: '1192.0000', tax: '238.4000' }],
      tax: '238.4000',
      cess: '9.5360',
      total: '247.9360',
    },
    covered_total: '247.9360',
    rules: [SET_OFF_RULE],
  },
  profile: PREVIEW.profile,
  disclaimer: PREVIEW.disclaimer,
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(answer: Preview | { detail: string } = PREVIEW, status = 200, realised: (fy: string | null) => Realised = () => REALISED) {
  const posted: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/holdings') return json(HOLDINGS)
      if (url.pathname === '/api/tax/realised') return json(realised(url.searchParams.get('fy')))
      if (url.pathname === '/api/tax/preview' && request.method === 'POST') {
        posted.push(await request.json())
        return json(answer, status)
      }
      return json({ detail: 'Not found' }, 404)
    }),
  )
  return posted
}

async function runPreview(user: ReturnType<typeof userEvent.setup>, price = '') {
  const form = within(await screen.findByRole('form', { name: 'Sell preview' }))
  await user.selectOptions(form.getByRole('combobox', { name: 'Holding' }), '1|INE009A01021')
  if (price) await user.type(form.getByRole('textbox', { name: 'Price per unit' }), price)
  await user.click(form.getByRole('button', { name: 'Preview' }))
  return within(await screen.findByRole('region', { name: 'Sell preview result' }))
}

describe('Tax lot desk', () => {
  it('sends the holding, quantity and price, and shows lots, tax and the waiting line', async () => {
    const posted = stubApi()
    const user = userEvent.setup()
    renderApp('/tax-lots')

    const result = await runPreview(user, '2400')

    expect(posted).toEqual([{ account_id: 1, target: 'INE009A01021', quantity: '50', sale_date: null, price: '2400' }])
    expect(result.getByText(/the close on 19 Nov 2026, the latest stored/)).toBeInTheDocument()
    expect(result.getByRole('button', { name: 'Estimated tax, how was this calculated' })).toHaveTextContent('₹4,160.00')
    const lots = within(result.getByRole('table', { name: 'Lots used' }))
    expect(lots.getByText('Short-term')).toBeInTheDocument()
    expect(lots.getByText('Long-term in 1 day, 21 Nov 2026')).toBeInTheDocument()
    expect(lots.getByText('+₹20,000.00')).toBeInTheDocument()
    const waiting = within(result.getByRole('region', { name: 'Waiting' }))
    expect(waiting.getByText('Waiting 1 day changes tax by −₹4,160.00')).toBeInTheDocument()
    expect(waiting.getByText(/The price is held constant; prices move\. Information only/)).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('not tax advice')
  })

  it('opens the working of a rule’s tax with its source and verified date', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    await user.click(result.getByRole('button', { name: `Tax under rule ${RULE.code}, how was this calculated` }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('₹20,000.00 × 20.00%')).toBeInTheDocument()
    expect(drawer.getByText('Stored tax rule, verified on 20 Nov 2026, as of 20 Nov 2026')).toBeInTheDocument()
    expect(drawer.getByRole('link', { name: RULE.sources[0]!.url })).toHaveAttribute('href', RULE.sources[0]!.url)
    expect(drawer.getByText(RULE.sources[0]!.passage)).toBeInTheDocument()
    await user.click(drawer.getByRole('button', { name: 'Close' }))

    await user.click(result.getByRole('button', { name: 'This sale alone, how was this calculated' }))
    const total = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(total.getByText('(₹4,000.00 + ₹0.00) × 4.00%')).toBeInTheDocument()
  })

  it('shows what a loss is worth after set-off against the year’s gains, with the rule behind it', async () => {
    const SLAB = { term: 'short' as const, rate_percent: '25', rate_from: 'slab' as const, exemption: null, section: 'Slab rates (no special rate)' }
    const loss: Preview = {
      ...PREVIEW,
      totals: [{ term: 'short', quantity: '50', proceeds: '120000.0000', cost: '125000.0000', gain: '-5000.0000', parts: 1 }],
      estimate: { ...ESTIMATE, buckets: [], tax: '0.0000', cess: '0.0000', covered_total: '0.0000', total: '0.0000' },
      waiting: [],
      year: {
        ...YEAR,
        items: [
          { source: 'profile', what: 'Profile: Short-term at slab', gain: '8000.0000', charge: SLAB, cannot_estimate: null },
          { source: 'sale', what: 'INFY: Buy on 1 Jun 2026 (transaction 1)', gain: '-5000.0000', charge: STCG_111A, cannot_estimate: null },
        ],
        without_sale: { ...NO_TAX, charges: [{ charge: SLAB, gains: '8000.0000', netted: '0', set_off: '0', remaining: '8000.0000', exemption_used: '0', taxable: '8000.0000', tax: '2000.0000' }], tax: '2000.0000', cess: '80.0000', total: '2080.0000' },
        with_sale: {
          ...NO_TAX,
          losses: [{ loss: 'short_this_year', amount: '5000.0000', set_off: '5000.0000', carried_forward: '0.0000' }],
          steps: [{ loss: 'short_this_year', against: SLAB, amount: '5000.0000', rule: 'set_off.short_term' }],
          charges: [{ charge: SLAB, gains: '8000.0000', netted: '0', set_off: '5000.0000', remaining: '3000.0000', exemption_used: '0', taxable: '3000.0000', tax: '750.0000' }],
          tax: '750.0000',
          cess: '30.0000',
          total: '780.0000',
        },
        sale_tax: '-1300.0000',
      },
    }
    stubApi(loss)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByRole('button', { name: 'Estimated tax, how was this calculated' })).toHaveTextContent('₹0.00')
    const year = within(result.getByRole('region', { name: 'The year after set-off' }))
    expect(year.getByText('This sale’s tax is ₹0.00. Its loss lowers the year’s tax by ₹1,300.00.')).toBeInTheDocument()
    expect(year.getByText(/This year’s net short-term loss of ₹5,000.00 set off against short-term at 25.00% \(your slab\)/)).toBeInTheDocument()
    expect(within(year.getByRole('table', { name: 'Gains of FY 2026-27, with the sale' })).getByText('₹750.00')).toBeInTheDocument()

    await user.click(year.getByRole('button', { name: 'The year after set-off, how was this calculated' }))
    const drawer = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(drawer.getByText('₹780.00 − ₹2,080.00')).toBeInTheDocument()
    expect(drawer.getByText('(₹8,000.00 − ₹0.00 − ₹5,000.00 − ₹0.00) × 25.00%')).toBeInTheDocument()
    expect(drawer.getByText(SET_OFF_RULE.sources[0]!.passage)).toBeInTheDocument()
  })

  it('shows cannot estimate with the reason and no total, still showing the gain', async () => {
    stubApi(CANNOT)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByRole('button', { name: 'Estimated tax, how was this calculated' })).toHaveTextContent('Cannot estimate')
    expect(within(result.getByRole('region', { name: 'Cannot estimate' })).getByText(`Cannot estimate: ${REVIEW_REASON}`)).toBeInTheDocument()
    const lots = within(result.getByRole('table', { name: 'Lots used' }))
    expect(lots.getByText(`Cannot estimate: ${REVIEW_REASON}`)).toBeInTheDocument()
    expect(lots.getByText('+₹20,000.00')).toBeInTheDocument()
    expect(result.getByText('Gain with no term')).toBeInTheDocument()
    expect(result.queryByText('₹0.00')).not.toBeInTheDocument()
  })

  it('shows a locked ELSS lot with its date and the missing exit load', async () => {
    const locked: Preview = {
      ...PREVIEW,
      key: '120503',
      isin: null,
      amfi_code: 120503,
      symbol: null,
      name: 'Tax Saver Fund',
      lots: [{ ...LOT, locked: true, locked_until: '2027-03-15', tax: 'locked' }],
      totals: [],
      locked_quantity: '50.000000',
      locked_note: '50 of the units asked are in ELSS lots still locked, the last until 15 Mar 2027.',
      estimate: { ...ESTIMATE, buckets: [], tax: '0.0000', cess: '0.0000', covered_total: '0.0000', total: '0.0000' },
      waiting: [],
      exit_load_note: 'Exit load: not entered for this scheme, so the proceeds have none.',
    }
    stubApi(locked)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByText(/still locked, the last until 15 Mar 2027/)).toBeInTheDocument()
    expect(result.getByText('Locked until 15 Mar 2027: cannot be sold before then')).toBeInTheDocument()
    expect(result.getByRole('button', { name: 'Estimated tax, how was this calculated' })).toHaveTextContent('Nothing sellable')
    expect(result.getByText(/Exit load: not entered for this scheme/)).toBeInTheDocument()
    expect(result.getByRole('link', { name: 'Enter the exit load' })).toHaveAttribute('href', '/funds/120503')
  })

  it('shows each lot’s exit load, the total, proceeds after it and when it falls', async () => {
    const lot = (origin: string, acquired: string, load: PreviewLot['load'], amount: string, gain: string): PreviewLot => ({
      ...LOT,
      origin,
      acquired_on: acquired,
      quantity: '100.000000',
      proceeds: '1200.0000',
      cost: '1000.0000',
      exit_load: amount,
      gain,
      load,
    })
    const funded: Preview = {
      ...PREVIEW,
      key: '140000',
      isin: null,
      amfi_code: 140000,
      symbol: null,
      name: 'Flexi Cap Fund',
      proceeds: '2400.0000',
      lots: [
        lot('Buy on 19 Nov 2025 (transaction 1)', '2025-11-19', { percent: '0.5000', tier_within: 24, tier_ends_on: '2027-11-19', amount: '6.0000', changes_on: '2027-11-20', days_to_change: 365, next_percent: '0', next_amount: '0.0000' }, '6.0000', '194.0000'),
        lot('Buy on 20 Nov 2025 (transaction 2)', '2025-11-20', { percent: '1.0000', tier_within: 12, tier_ends_on: '2026-11-20', amount: '12.0000', changes_on: '2026-11-21', days_to_change: 1, next_percent: '0.5000', next_amount: '6.0000' }, '12.0000', '188.0000'),
      ],
      exit_load: {
        unit: 'months',
        tiers: [
          { within: 12, load_percent: '1.0000' },
          { within: 24, load_percent: '0.5000' },
        ],
        document_url: 'https://example.com/sid.pdf',
        checked_on: '2026-11-20',
        note: '10% of units free each year',
        summary: '1% within 12 months; 0.5% within 24 months; nil after 24 months.',
        updated_at: '2026-11-20T10:00:00+05:30',
      },
      exit_load_total: '18.0000',
      proceeds_after_load: '2382.0000',
      exit_load_sources: [{ url: 'https://www.sebi.gov.in/sebi_data/attachdocs/mar-2026/1774024028162.pdf', title: 'SEBI Master Circular for Mutual Funds, 20 Mar 2026, para 9.2', passage: '(b) Repurchase Price = Applicable NAV × (1 – Exit Load, if any)' }],
      load_waiting: [
        { on: '2026-11-21', days: 1, lots: ['Buy on 20 Nov 2025 (transaction 2)'], load_now: '12.0000', load_then: '6.0000', change: '-6.0000' },
        { on: '2027-11-20', days: 365, lots: ['Buy on 19 Nov 2025 (transaction 1)'], load_now: '6.0000', load_then: '0.0000', change: '-6.0000' },
      ],
    }
    stubApi(funded)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByRole('button', { name: 'Exit load, how was this calculated' })).toHaveTextContent('₹18.00')
    expect(result.getByText('₹2,382.00')).toBeInTheDocument()
    const lots = within(result.getByRole('table', { name: 'Lots used' }))
    expect(lots.getByText('₹12.00')).toBeInTheDocument()
    expect(lots.getByText('1%, 0.5% from 21 Nov 2026 (1 day)')).toBeInTheDocument()
    expect(lots.getByText('0.5%, 0% from 20 Nov 2027 (365 days)')).toBeInTheDocument()
    const waiting = within(result.getByRole('region', { name: 'Exit load waiting' }))
    expect(waiting.getByText('Waiting 1 day changes exit load by −₹6.00')).toBeInTheDocument()
    expect(result.getByText(/Not applied: 10% of units free each year/)).toBeInTheDocument()
    expect(result.getByRole('link', { name: 'Scheme document' })).toHaveAttribute('href', 'https://example.com/sid.pdf')

    await user.click(lots.getByRole('button', { name: 'Gain on the lot Buy on 20 Nov 2025 (transaction 2), how was this calculated' }))
    const gain = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(gain.getByText('₹1,200.00 − ₹0.00 − ₹12.00 − ₹1,000.00 − ₹0.00')).toBeInTheDocument()
    expect(gain.getByRole('link', { name: 'SEBI Master Circular for Mutual Funds, 20 Mar 2026, para 9.2' })).toBeInTheDocument()
    await user.click(gain.getByRole('button', { name: 'Close' }))

    await user.click(lots.getByRole('button', { name: 'Exit load on the lot Buy on 20 Nov 2025 (transaction 2), how was this calculated' }))
    const load = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(load.getByText('₹1,200.00 × 1%')).toBeInTheDocument()
    expect(load.getByText(/Within 12 months of allotment on 20 Nov 2025, which runs to 20 Nov 2026/)).toBeInTheDocument()
    expect(load.getByText('Not applied: 10% of units free each year')).toBeInTheDocument()
  })

  it('reads at 320 px: the lots table stacks, so the exit load reads on its own', async () => {
    stubApi()
    window.innerWidth = 320
    window.dispatchEvent(new Event('resize'))
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByRole('table', { name: 'Lots used' })).toHaveAttribute('role', 'table')
  })

  it('shows a refusal in words', async () => {
    stubApi({ detail: 'The account holds 50 units, fewer than the 60 asked.' }, 422)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const form = within(await screen.findByRole('form', { name: 'Sell preview' }))
    await user.selectOptions(form.getByRole('combobox', { name: 'Holding' }), '1|INE009A01021')
    await user.type(form.getByRole('textbox', { name: 'Quantity' }), '60')
    await user.click(form.getByRole('button', { name: 'Preview' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The account holds 50 units, fewer than the 60 asked.')
  })

  it('shows the year’s realised gains by class and term with the tax after set-off and its working', async () => {
    stubApi()
    const user = userEvent.setup()
    renderApp('/tax-lots')

    const card = within(await screen.findByRole('region', { name: 'Realised gains, FY 2026-27' }))
    expect(await card.findByText('Listed equity shares, short-term')).toBeInTheDocument()
    expect(within(card.getByRole('table', { name: 'Gains of FY 2026-27, after set-off' })).getByText('₹238.40')).toBeInTheDocument()
    const parts = within(card.getByRole('table', { name: 'Realised parts of lots' }))
    expect(parts.getByText('INFY, sold 1 Sep 2026')).toBeInTheDocument()
    expect(parts.getByText(STCG_111A.section)).toBeInTheDocument()
    expect(card.getByRole('link', { name: 'Download the parts as CSV' })).toHaveAttribute('href', '/api/tax/realised.csv?fy=2026')
    expect(card.queryByRole('table', { name: 'Realised tax by rule' })).not.toBeInTheDocument()

    await user.click(card.getByRole('button', { name: 'Tax on realised gains after set-off, how was this calculated' }))
    const working = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(working.getByText('Tax on realised gains, FY 2026-27 after set-off')).toBeInTheDocument()
    expect(working.getByText('Sold this year: INFY, sold 1 Sep 2026: Buy on 20 Nov 2025 (transaction 1)')).toBeInTheDocument()
  })

  it('picks another financial year from the years with a sell', async () => {
    const earlier: Realised = {
      ...REALISED,
      financial_year: 2024,
      start: '2024-04-01',
      before: '2025-04-01',
      parts: [],
      groups: [],
      year: { ...REALISED.year, profile_note: 'The profile’s realised gains are for FY 2026-27, not FY 2024-25, so they are left out.', tax: NO_TAX, covered_total: '0.0000' },
    }
    stubApi(PREVIEW, 200, (fy) => (fy === '2024' ? earlier : REALISED))
    const user = userEvent.setup()
    renderApp('/tax-lots')

    const picker = await screen.findByRole('combobox', { name: 'Financial year' })
    expect(within(picker).getAllByRole('option').map((option) => option.textContent)).toEqual(['FY 2024-25', 'FY 2025-26', 'FY 2026-27'])
    await user.selectOptions(picker, '2024')

    const card = within(await screen.findByRole('region', { name: 'Realised gains, FY 2024-25' }))
    expect(await card.findByText('No sell entered from 1 Apr 2024 to 1 Apr 2025, the day after the year.')).toBeInTheDocument()
    expect(card.getByRole('button', { name: 'Tax on realised gains after set-off, how was this calculated' })).toHaveTextContent('₹0.00')
    expect(card.getByText(/not FY 2024-25, so they are left out\. Its carried-forward losses are left out too\./)).toBeInTheDocument()
  })

  it('carries the profile’s losses forward when nothing is sold, with the rule on carrying them', async () => {
    const quiet: Realised = {
      ...REALISED,
      parts: [],
      groups: [],
      year: {
        ...REALISED.year,
        short_carried_in: '30000.0000',
        tax: { ...NO_TAX, losses: [{ loss: 'short_carried', amount: '30000.0000', set_off: '0.0000', carried_forward: '30000.0000' }], short_carried_forward: '30000.0000' },
        covered_total: '0.0000',
        rules: [SET_OFF_RULE, { ...SET_OFF_RULE, code: 'carry_forward.return_filed', says: 'Only a loss determined in a return filed by the due date is carried forward.' }],
      },
    }
    stubApi(PREVIEW, 200, () => quiet)
    renderApp('/tax-lots')

    const card = within(await screen.findByRole('region', { name: 'Realised gains, FY 2026-27' }))
    expect(await card.findByText('Losses carried in from your profile: ₹30,000.00 short-term, ₹0.00 long-term.')).toBeInTheDocument()
    expect(card.getByText('Carried forward: ₹30,000.00 short-term, for up to eight tax years.')).toBeInTheDocument()
    expect(card.getByText('Only a loss determined in a return filed by the due date is carried forward.')).toBeInTheDocument()
    expect(card.queryByRole('link', { name: 'Download the parts as CSV' })).not.toBeInTheDocument()
  })

  it('says what it can estimate when a part cannot be, and the first three reasons', async () => {
    const reasons = ['First reason.', 'Second reason.', 'Third reason.', 'Fourth reason.', 'Fifth reason.']
    const partial: Realised = {
      ...REALISED,
      year: { ...REALISED.year, tax: { ...REALISED.year.tax, cannot_estimate: reasons, complete: false, total: null } },
    }
    stubApi(PREVIEW, 200, () => partial)
    renderApp('/tax-lots')

    const card = within(await screen.findByRole('region', { name: 'Realised gains, FY 2026-27' }))
    expect(await card.findByRole('button', { name: 'Tax on realised gains after set-off, how was this calculated' })).toHaveTextContent('Cannot estimate')
    expect(card.getByText('₹247.94 on the parts that can be estimated.')).toBeInTheDocument()
    const listed = within(card.getByRole('list', { name: 'Why the year cannot be estimated' })).getAllByRole('listitem')
    expect(listed.map((item) => item.textContent)).toEqual(['Cannot estimate: First reason.', 'Cannot estimate: Second reason.', 'Cannot estimate: Third reason.', 'And 2 more, each in the working.'])
  })
})
