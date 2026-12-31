import type { Today, TodayBuy, TodayDay, TodayFacts, TodayHold, TodayMarket, TodayNoCall, TodayProgress, TodaySell, TodayTrim } from '../api/today'

/** Today's calls for tests: one Today v2 day with every verb, and a trim from a day built before it. */

export function facts(overrides: Partial<TodayFacts> = {}): TodayFacts {
  return {
    rank: 150,
    close: '1235.00',
    ema50: '1300.00',
    ema200: '1350.00',
    from_high: '-18.2',
    fund_rank: null,
    conviction_rank: null,
    trend: -1,
    atr: '24.70',
    atr_pct: '2.00',
    exit_line: '1350.00',
    exit_pct: '9.31',
    ...overrides,
  }
}

/** Nothing done yet of `order`, or no progress when the order waits. */
function untold(order: { shares: number } | null): TodayProgress | null {
  return order === null ? null : { state: 'open', filled: 0, left: order.shares }
}

export function sell(overrides: Partial<TodaySell> = {}): TodaySell {
  return {
    verb: 'sell',
    stock: { isin: 'INE002A01018', symbol: 'RELIANCE', name: 'Reliance Industries', sector: 'Energy' },
    held: '130',
    facts: facts(),
    order: { shares: 49, amount: '60515.00' },
    later: null,
    tax: { short_gain: '-600.00', long_gain: '-3000.00', waits: [], behind: '0.00', short: [] },
    ...overrides,
    progress: overrides.progress ?? untold(overrides.order === undefined ? { shares: 49 } : overrides.order),
  }
}

export function trim(overrides: Partial<TodayTrim> = {}): TodayTrim {
  return {
    verb: 'trim',
    stock: { isin: 'INE040A01034', symbol: 'HDFCBANK', name: 'HDFC Bank', sector: 'Financials' },
    held: '60',
    keep: 35,
    facts: facts({ rank: 60, trend: 1, close: '1750.00' }),
    order: { shares: 25, amount: '43750.00' },
    later: null,
    tax: null,
    ...overrides,
    progress: overrides.progress ?? untold(overrides.order === undefined ? { shares: 25 } : overrides.order),
  }
}

export function buy(overrides: Partial<TodayBuy> = {}): TodayBuy {
  return {
    verb: 'buy',
    stock: { isin: 'INE758T01015', symbol: 'ETERNAL', name: 'Eternal', sector: 'Consumer Discretionary' },
    held: '0',
    facts: facts({ rank: 4, trend: 1, close: '333.00', ema50: '310.00', ema200: '280.00', from_high: '-2.1', fund_rank: 3, atr: '9.99', atr_pct: '3.00', exit_line: '280.00', exit_pct: '-15.92' }),
    limit: '336.35',
    share_cost: '336.75',
    target: '51146.00',
    exit_from_limit_pct: '-16.75',
    long_term_from: '2027-12-24',
    order: { shares: 151, limit: '336.35', amount: '50788.85' },
    later: null,
    ...overrides,
    progress: overrides.progress ?? untold(overrides.order === undefined ? { shares: 151 } : overrides.order),
  }
}

export function hold(overrides: Partial<TodayHold> = {}): TodayHold {
  return {
    verb: 'hold',
    stock: { isin: 'INE009A01021', symbol: 'INFY', name: 'Infosys', sector: 'Information Technology' },
    held: '20',
    value: '32000.00',
    facts: facts({ rank: 30, trend: 1, close: '1600.00', exit_line: '1450.00', exit_pct: '-9.38' }),
    short: [{ quantity: '5', long_term_from: '2027-03-01' }],
    ...overrides,
  }
}

export function noCall(overrides: Partial<TodayNoCall> = {}): TodayNoCall {
  return {
    verb: 'no_call',
    stock: { isin: 'INE0J1Y01017', symbol: 'JPL', name: 'Jaiprakash Power', sector: 'Utilities' },
    held: '100',
    value: '1800.00',
    why: 'short_history',
    ...overrides,
  }
}

export function market(overrides: Partial<TodayMarket> = {}): TodayMarket {
  return {
    regime: 'green',
    nifty500: '23410.55',
    nifty500_ema200: '22470.10',
    nifty500_vs_ema_pct: '4.19',
    breadth: '62.5',
    breadth_line: '50',
    vix: '13.42',
    vix_day: '2026-11-20',
    ...overrides,
  }
}

export function day(overrides: Partial<TodayDay> = {}): TodayDay {
  return {
    trade_date: '2026-12-23',
    prices_session: '2026-12-22',
    built_at: '2026-12-23T03:22:00Z',
    groww_synced_at: '2026-12-23T03:20:00Z',
    rule_version: 2,
    stock_value: '613749.00',
    freed_cash: '0.00',
    slot: '51145.75',
    pool: 200,
    slots: 12,
    kept: 9,
    sector_cap: 3,
    buy_rank: 15,
    hold_rank: 60,
    market: market(),
    calls: [
      sell(),
      sell({ stock: { isin: 'INE155A01022', symbol: 'TMPV', name: 'Tata Motors PV', sector: 'Consumer Discretionary' }, held: '104', order: { shares: 104, amount: '41600.00' }, tax: null }),
      sell({ stock: { isin: 'INE021A01026', symbol: 'ASIANPAINT', name: 'Asian Paints', sector: 'Materials' }, held: '12', order: null, later: 'long_term', tax: { short_gain: '-800.00', long_gain: '0.00', waits: [{ quantity: '12', long_term_from: '2027-10-08' }], behind: '0.00', short: [] } }),
      buy(),
      buy({ stock: { isin: 'INE361B01024', symbol: 'DIVISLAB', name: "Divi's Laboratories", sector: 'Health Care' }, limit: '6040.00', share_cost: '6050.40', order: { shares: 8, limit: '6040.00', amount: '48320.00' } }),
      buy({ stock: { isin: 'INE0Q9301021', symbol: 'ACUTAAS', name: 'Acutaas Chemicals', sector: 'Health Care' }, order: null, later: 'book_full' }),
      hold(),
      noCall(),
    ],
    hedge: [
      { isin: 'INF204KB17I5', symbol: 'GOLDBEES', name: 'Nippon India ETF Gold BeES', quantity: '440', close: '120.00', value: '52800.00' },
      { isin: 'INF204KC1402', symbol: 'SILVERBEES', name: 'Nippon India Silver ETF', quantity: '298', close: '109.46', value: '32618.00' },
    ],
    since: null,
    ...overrides,
  }
}

export function today(overrides: Partial<Today> = {}): Today {
  return { waiting: null, groww_synced_at: '2026-12-23T03:20:00Z', closed: false, opens_at: '2026-12-23T09:15:00+05:30', closes_at: '2026-12-23T15:30:00+05:30', day: day(), ...overrides }
}
