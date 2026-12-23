import type { Today, TodayBuy, TodayDay, TodayFacts, TodayHold, TodayNoCall, TodayProgress, TodaySell, TodayTrim } from '../api/today'

/** Today's calls for tests: one day with every verb, from the mockup of 23 Dec 2026. */

export function facts(overrides: Partial<TodayFacts> = {}): TodayFacts {
  return {
    rank: 150,
    close: '1235.00',
    ema50: '1300.00',
    ema200: '1350.00',
    from_high: '-18.2',
    fund_rank: null,
    conviction_rank: null,
    momentum: -1,
    trend: -1,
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
    tax: { short_gain: '-600.00', long_gain: '-3000.00', waits: [], behind: '0.00' },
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
    facts: facts({ rank: 60, momentum: 0, trend: 1, close: '1750.00' }),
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
    facts: facts({ rank: 4, momentum: 2, trend: 1, close: '333.00', ema50: '310.00', ema200: '280.00', from_high: '-2.1', fund_rank: 3 }),
    share_cost: '336.75',
    order: { shares: 36, limit: '336.35', amount: '12108.60' },
    by_money: false,
    later: null,
    ...overrides,
    progress: overrides.progress ?? untold(overrides.order === undefined ? { shares: 36 } : overrides.order),
  }
}

export function hold(overrides: Partial<TodayHold> = {}): TodayHold {
  return {
    verb: 'hold',
    stock: { isin: 'INE009A01021', symbol: 'INFY', name: 'Infosys', sector: 'Information Technology' },
    held: '20',
    value: '32000.00',
    facts: facts({ rank: 30, momentum: 1, trend: 1 }),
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

export function day(overrides: Partial<TodayDay> = {}): TodayDay {
  return {
    trade_date: '2026-12-23',
    prices_session: '2026-12-22',
    built_at: '2026-12-23T03:22:00Z',
    groww_synced_at: '2026-12-23T03:20:00Z',
    stock_value: '613749.00',
    freed_cash: '0.00',
    slot: '30687.45',
    pool: 200,
    most_sales: 3,
    most_buys: 2,
    slots: 20,
    order_slots: 2,
    most_slots: 2,
    trim_slots: '2.5',
    sector_cap: 5,
    buy_rank: 20,
    calls: [
      sell(),
      sell({ stock: { isin: 'INE155A01022', symbol: 'TMPV', name: 'Tata Motors PV', sector: 'Consumer Discretionary' }, held: '104', order: { shares: 104, amount: '41600.00' }, tax: null }),
      sell({ stock: { isin: 'INE021A01026', symbol: 'ASIANPAINT', name: 'Asian Paints', sector: 'Materials' }, held: '12', order: null, later: 'long_term', tax: { short_gain: '-800.00', long_gain: '0.00', waits: [{ quantity: '12', long_term_from: '2027-10-08' }], behind: '-800.00' } }),
      sell({ stock: { isin: 'INE018A01030', symbol: 'LT', name: 'Larsen & Toubro', sector: 'Industrials' }, held: '8', order: null, later: 'paced', tax: null }),
      buy({ order: null, later: 'no_cash' }),
      buy({ stock: { isin: 'INE361B01024', symbol: 'DIVISLAB', name: "Divi's Laboratories", sector: 'Health Care' }, order: null, later: 'no_cash' }),
      buy({ stock: { isin: 'INE0Q9301021', symbol: 'ACUTAAS', name: 'Acutaas Chemicals', sector: 'Health Care' }, order: null, later: 'sector_cap' }),
      hold(),
      noCall(),
    ],
    hedge: [
      { symbol: 'GOLDBEES', name: 'Nippon India ETF Gold BeES', quantity: '440', value: '52800.00' },
      { symbol: 'SILVERBEES', name: 'Nippon India Silver ETF', quantity: '298', value: '32618.00' },
    ],
    since: null,
    ...overrides,
  }
}

export function today(overrides: Partial<Today> = {}): Today {
  return { waiting: null, groww_synced_at: '2026-12-23T03:20:00Z', closed: false, closes_at: '2026-12-23T15:30:00+05:30', day: day(), ...overrides }
}
