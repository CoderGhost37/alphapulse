import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Holdings } from '../api/holdings'
import type { Bucket, Preview, PreviewLot, Realised } from '../api/taxDesk'
import { renderApp } from '../test/renderApp'

const XIRR = { percent: null, reason: 'Not needed here.', flows: [], npv_residual: null }
const TOTALS = { invested: '10000.0000', value: '12500.0000', priced_invested: '10000.0000', gain: '2500.0000', gain_percent: '25.0000', unpriced: 0, xirr: XIRR, day_change: null, day_change_percent: null, day_change_counted: 0, day_change_left_out: 0, income: '0.0000', income_tds: '0.0000' }

const HOLDINGS: Holdings = {
  as_of: '2026-11-20',
  totals: TOTALS,
  accounts: [
    {
      account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' },
      totals: TOTALS,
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

const GOLD_REASON = 'Rule gold_silver_etf.ltcg.2025-04-01 needs review: no official page read names gold or silver ETFs under these rules.'

const CANNOT: Preview = {
  ...PREVIEW,
  symbol: 'GOLDBEES',
  name: 'Nippon India ETF Gold BeES',
  tax_asset_class: 'gold_silver_etf',
  lots: [{ ...LOT, term: { term: null, rule_code: null, long_term_from: null, reason: GOLD_REASON, recheck_due: false }, tax: 'cannot_estimate', cannot_estimate: GOLD_REASON, days_to_long_term: null }],
  totals: [{ term: null, quantity: '50', proceeds: '120000.0000', cost: '100000.0000', gain: '20000.0000', parts: 1 }],
  estimate: { ...ESTIMATE, buckets: [], cannot_estimate: [GOLD_REASON], complete: false, tax: '0.0000', cess: '0.0000', covered_total: '0.0000', total: null },
  waiting: [],
}

const REALISED: Realised = {
  financial_year: 2026,
  start: '2026-04-01',
  before: '2027-04-01',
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
    },
  ],
  groups: [{ tax_asset_class: 'listed_equity_share', term: 'short', gain: '1192.0000', parts: 1 }],
  estimate: { ...ESTIMATE, total: '247.9360', covered_total: '247.9360' },
  exemption: { financial_year: 2026, from_profile: '0.0000', profile_note: null, from_sells: '0', sells: 0, used: '0', unknown: null },
  profile: PREVIEW.profile,
  disclaimer: PREVIEW.disclaimer,
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubApi(answer: Preview | { detail: string } = PREVIEW, status = 200) {
  const posted: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const url = new URL(request.url)
      if (url.pathname === '/api/holdings') return json(HOLDINGS)
      if (url.pathname === '/api/tax/realised') return json(REALISED)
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

    await user.click(result.getByRole('button', { name: 'Estimated tax, how was this calculated' }))
    const total = within(await screen.findByRole('dialog', { name: 'How was this calculated' }))
    expect(total.getByText('(₹4,000.00 + ₹0.00) × 4.00%')).toBeInTheDocument()
  })

  it('shows cannot estimate with the reason and no total, still showing the gain', async () => {
    stubApi(CANNOT)
    const user = userEvent.setup()
    renderApp('/tax-lots')
    const result = await runPreview(user)

    expect(result.getByRole('button', { name: 'Estimated tax, how was this calculated' })).toHaveTextContent('Cannot estimate')
    expect(within(result.getByRole('region', { name: 'Cannot estimate' })).getByText(`Cannot estimate: ${GOLD_REASON}`)).toBeInTheDocument()
    const lots = within(result.getByRole('table', { name: 'Lots used' }))
    expect(lots.getByText(`Cannot estimate: ${GOLD_REASON}`)).toBeInTheDocument()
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
    expect(result.getByRole('link', { name: 'Open the scheme' })).toHaveAttribute('href', '/funds/120503')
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

  it('shows the year’s realised gains by class and term with the estimated tax', async () => {
    stubApi()
    renderApp('/tax-lots')

    const card = within(await screen.findByRole('region', { name: 'Realised gains, FY 2026-27' }))
    expect(await card.findByText('Listed equity shares, short-term')).toBeInTheDocument()
    expect(card.getByRole('button', { name: 'Estimated tax on realised gains, how was this calculated' })).toHaveTextContent('₹247.94')
    expect(within(card.getByRole('table', { name: 'Realised parts of lots' })).getByText('INFY, sold 1 Sep 2026')).toBeInTheDocument()
  })
})
