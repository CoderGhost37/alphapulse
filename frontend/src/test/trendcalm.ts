import type { TrendCalm, TrendCalmAdvice, TrendCalmBuy, TrendCalmMember } from '../api/trendcalm'

// A Trend 20 page and advice to build tests on: an open review with two sized buys, one held
// member and one held leaver. `midcapPage` is the same review as the midcap rule words it.

export function member(name: string, overrides: Partial<TrendCalmMember> = {}): TrendCalmMember {
  return {
    isin: `INE${name.slice(0, 6).toUpperCase().padEnd(6, 'X')}01`,
    name,
    symbol: name.toUpperCase().replace(/\s/g, ''),
    since: '2026-06-01',
    entry_price: '100.0000',
    rank: 3,
    kept_young: false,
    r12_pct: '62.0',
    vol_pct: '18.4',
    sector_code: 'banks',
    sector_name: 'Banks',
    price: { close: '1402.5', close_date: '2026-11-23' },
    ...overrides,
  }
}

export const MEMBERS = [member('Multi Commodity', { since: '2024-12-02', sector_name: 'Capital markets' }), member('Tata Consultancy', { since: '2013-06-03', sector_name: 'IT', rank: 44 })]

export function page(overrides: Partial<TrendCalm> = {}): TrendCalm {
  const period = (key: string, start: string, end: string, rule: string) => ({ key, start, end, rule, gross: '15.87', nifty: '11.05', basket: '13.69' })
  return {
    rule: 'trend20',
    name: 'Trend 20',
    pool: { words: '200 most traded', above: null },
    notes: { pool: null, members: null, record: null, fall: null },
    shared: [],
    shared_with: 'Midcap Trend 20',
    oil: { month: '2026-10', year_before: '2025-10', ratio: 2.0836 },
    rule_version: 2,
    first_published: null,
    waiting: null,
    rule_text: ['Twice a year the rule looks.', 'It holds the 20 steadiest risers.', 'A stock stays while it ranks.'],
    constants: [{ label: 'Reviews', value: 'Signal at the last session of May and November' }],
    review: { rule_version: 2, trade_date: '2026-06-01', signal_date: '2026-05-29', published_at: '2026-11-26T11:30:00+05:30', open: false, universe_size: 200, eligible: 450 },
    next_review: { signal_date: '2026-11-30', trade_date: '2026-12-01' },
    members: MEMBERS,
    entrants: [{ isin: 'INEVEDL01', name: 'Vedanta', symbol: 'VEDL' }],
    leavers: [{ isin: 'INEMARUTI01', name: 'Maruti Suzuki', symbol: 'MARUTI', since: '2024-06-03', why: 'rank', rank: 57, keep_rank: 50 }],
    record: {
      label: 'recomputed history',
      first_trade: '2006-06-01',
      last_session: '2026-11-23',
      years: '20.48',
      start_amount: '600000',
      reviews: 41,
      fixes: { ticks: 16, actions: 56, demergers: 4 },
      chart: [
        { day: '2006-06-01', rule: '598817', nifty: '600000' },
        { day: '2026-11-23', rule: '9459892', nifty: '4561299' },
      ],
      periods: [period('2006-11', '2006-06-01', '2011-12-30', '11.98'), period('whole', '2006-06-01', '2026-11-23', '14.51')],
      worst_fall: { rule: '-62.97', gross: '-63.05', nifty: '-59.86', basket: '-64.85' },
      calendar_years: [
        { year: 2025, rule: '6.99', nifty: '10.51' },
        { year: 2026, rule: '-7.88', nifty: '-2.98' },
      ],
      years_ahead: 13,
      sold: { rule: '9459892', rule_pct: '14.42', nifty: '4561299', nifty_pct: '10.41' },
      charges_before_final: '129948',
      tax_before_final: '1020667',
      charges_total: '140356',
      tax_total: '1148540',
      orders: 590,
      orders_a_year: '28.8',
      starts: [{ years: 5, count: 31, in_profit: 31, ahead: 31, median_rule: '16.29', median_nifty: '10.56', worst_rule: '4.88', worst_nifty: '0.02', worst_gap: '1.12', best_gap: '8.88' }],
      month_pairs: [
        { months: [2, 8], marked: '13.35', sold: '13.20', worst_fall: '-61.05', own: false },
        { months: [5, 11], marked: '14.51', sold: '14.42', worst_fall: '-62.97', own: true },
      ],
      small: { amount: '150000', marked_pct: '14.92', sold: '2556458', sold_pct: '14.85', charges_before_final: '47014', charges_total: '50458', tax_total: '199508', worst_fall: '-62.93', fell_to: '55605' },
    },
    caveats: ['The record is a replay on stocks that are in the Nifty 500 today.', 'The rule has no live record. Every figure here is a replay.'],
    taken_at: '2026-11-26T11:30:00+05:30',
    restated: false,
    ...overrides,
  }
}

export function buy(name: string, overrides: Partial<TrendCalmBuy> = {}): TrendCalmBuy {
  const m = member(name)
  return {
    isin: m.isin,
    name,
    symbol: m.symbol,
    reason: { signal_date: '2026-11-30', kept_young: false, rank: m.rank, r12_pct: '62.0', universe_size: 200 },
    price: { close: '700', close_date: '2026-11-23' },
    sizing: 'shares',
    shares: 10,
    amount: '7000.00',
    charges: '9.12',
    ...overrides,
  }
}

export function advice(overrides: Partial<TrendCalmAdvice> = {}): TrendCalmAdvice {
  return {
    pool: { words: '200 most traded', above: null },
    shared: [],
    budget: '150000.00',
    slot: '7500.00',
    sizing: true,
    sizes_until: '2099-12-31',
    in_window: true,
    groww_waiting: null,
    upcoming_trade: null,
    waiting: null,
    review_date: '2026-12-01',
    window_ends: '2026-12-30',
    next_review: '2027-06-01',
    holdings_as_of: '2026-12-01',
    groww_synced_at: '2026-12-01T16:30:00+05:30',
    buys: [buy('Multi Commodity'), buy('Costly Mills', { sizing: 'above_slot', shares: null, amount: null, charges: null, reason: { signal_date: '2026-11-30', kept_young: false, rank: 9, r12_pct: '62.0', universe_size: 200 } })],
    held: [{ isin: 'INETATACO01', name: 'Tata Consultancy', symbol: 'TCS', reason: { signal_date: '2026-11-30', kept_young: false, rank: 44, r12_pct: '1.0', universe_size: 200 }, price: null, quantity: '4' }],
    left: [
      {
        isin: 'INEMARUTI01',
        name: 'Maruti Suzuki',
        symbol: 'MARUTI',
        since: '2024-06-03',
        left_on: '2026-12-01',
        why: 'rank',
        rank: 57,
        keep_rank: 50,
        price: null,
        quantity: '3',
        fund_rank: 12,
        pending: false,
        own: null,
      },
    ],
    buy_amount: '7000.00',
    buy_charges: '9.12',
    ...overrides,
  }
}

/** The page as the midcap rule's response words it: its name, its pool and what the research found. */
export function midcapPage(overrides: Partial<TrendCalm> = {}): TrendCalm {
  return page({
    rule: 'midcap20',
    name: 'Midcap Trend 20',
    pool: { words: '101st to 300th most traded', above: '100 most traded' },
    notes: {
      pool: "Ranks 101 to 300 by traded value among eligible stocks of today's Nifty 500.",
      members: 'About 8 of its 20 stocks are usually in Trend 20 too; each rule counts your whole Groww book as its own.',
      record: 'Research replay from May 2012, May and November reviews, sold and taxed: 30.6% a year.',
      fall: "Since 2012 the replay's worst fall was about 35% on these dates (about 50% on the worst timing).",
    },
    shared_with: 'Trend 20',
    ...overrides,
  })
}
