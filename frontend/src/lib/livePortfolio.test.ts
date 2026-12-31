import { describe, expect, it } from 'vitest'
import type { Holding, Holdings, HoldingTotals, WithoutLots } from '../api/holdings'
import type { LiveQuote, LiveView } from '../api/live'
import { feed } from '../test/eventSource'
import { atLivePrices } from './livePortfolio'

const AT = '2026-11-23T11:00:00+05:30'

function holding(isin: string | null, overrides: Partial<Holding> = {}): Holding {
  return {
    key: isin ?? '120503', isin, amfi_code: null, symbol: isin, name: isin ?? 'A fund', asset_class: 'equity', quantity: '3', cost: '300.0000', fees: '0.3000', invested: '300.3000',
    price: { kind: isin === null ? 'nav' : 'close', value: '110.10000000', day: '2026-11-20', stale: null }, missing_price: null, value: '330.3000', gain: '30.0000', gain_percent: '9.9900',
    weight: '50.0000', realised_gain: '0.0000', income: '0.0000', income_tds: '0.0000', payouts: 0, open_lots: 1, xirr: { percent: null, reason: null, flows: [], npv_residual: null }, issues: [],
    day_change: null, day_change_missing: null, class_confirmed: null, pending_actions: [], reconciliation: null, ...overrides,
  }
}

function unlotted(isin: string): WithoutLots {
  return {
    key: isin, isin, symbol: isin, name: isin, asset_class: 'equity', quantity: '2', average_price: null, price: { kind: 'close', value: '50.00000000', day: '2026-11-20', stale: null }, missing_price: null, value: '100.0000',
    reconciliation: { status: 'no_lots', broker_quantity: '2', lots_quantity: null, as_of: '2026-11-23' },
  }
}

function totals(value: string, invested: string, without = '0.0000'): HoldingTotals {
  return {
    invested, value, priced_invested: invested, gain: '0.0000', gain_percent: '0.0000', unpriced: 0, xirr: { percent: null, reason: null, flows: [], npv_residual: null }, day_change: null, day_change_percent: null,
    day_change_counted: 0, day_change_left_out: 0, income: '0.0000', income_tds: '0.0000', without_lots: 0, without_lots_value: without, without_lots_unpriced: 0,
  }
}

function book(holdings: Holding[], without_lots: WithoutLots[] = []): Holdings {
  const sums = totals('660.6000', '600.6000', without_lots.length ? '100.0000' : '0.0000')
  return { as_of: '2026-11-23', totals: sums, accounts: [{ account: { id: 1, kind: 'demat', institution: 'Groww', number: 'Main' }, holdings, without_lots, totals: sums }] }
}

const quote = (price: string, overrides: Partial<LiveQuote> = {}): LiveQuote => ({ price, previous_close: '110.10', traded_at: AT, quantity: 1, circuit: null, ...overrides })

function view(quotes: Record<string, LiveQuote>): LiveView {
  return { quotes, feed: feed('live', AT), now: Date.parse(AT), open: true }
}

describe('atLivePrices', () => {
  it('works out value, gain and weight from the stored count and cost, to the paisa, and the totals with them', () => {
    const read = book([holding('A'), holding('B')])
    const live = atLivePrices(read, view({ 'isin:A': quote('120.35') }))
    const [a, b] = live.accounts[0].holdings
    expect([a.value, a.gain, a.gain_percent]).toEqual(['361.0500', '60.7500', '20.2298'])
    expect(b).toMatchObject({ value: '330.3000', gain: '30.0000' })
    expect(b.live).toBeUndefined()
    expect(live.totals).toMatchObject({ value: '691.3500', gain: '90.7500', gain_percent: '15.1099' })
    expect(live.accounts[0].totals).toEqual(live.totals)
    expect([a.weight, b.weight]).toEqual(['52.2239', '47.7761'])
    expect(live.live).toBe(1)
  })

  it('gives a holding with no known cost its value only', () => {
    const live = atLivePrices(book([], [unlotted('U')]), view({ 'isin:U': quote('60.05', { previous_close: '50.00' }) }))
    expect(live.accounts[0].without_lots[0]).toMatchObject({ value: '120.1000' })
    expect(live.accounts[0].without_lots[0]).not.toHaveProperty('gain')
    expect(live.totals).toMatchObject({ value: '660.6000', without_lots_value: '120.1000' })
  })

  it.each([
    ['with no newer trade', holding('A'), quote('120.35', { traded_at: '2026-11-20T15:29:00+05:30' })],
    ['with a split or bonus not entered', holding('A', { pending_actions: ['A 1:2 split is not entered.'] }), quote('60.00')],
    ['whose previous close moved', holding('A'), quote('60.00', { previous_close: '55.05' })],
    ['whose previous close is missing', holding('A'), quote('60.00', { previous_close: null })],
    ['whose previous close is zero', holding('A'), quote('60.00', { previous_close: '0' })],
    ['that is a fund', holding(null), quote('120.35')],
    ['with no stored price', holding('A', { price: null, value: null, gain: null }), quote('120.35')],
    ['that is sold out', holding('A', { quantity: '0', value: '0.0000' }), quote('120.35')],
  ])('keeps the stored figures of a holding %s', (_, row, live) => {
    const read = book([row])
    expect(atLivePrices(read, view({ 'isin:A': live }))).toEqual({ ...read, live: 0 })
  })
})
