import type { ConvictionStock, FundConviction, FundPick, FundPicks, PicksMonth, PicksMover, PicksPlan, PicksPortfolio, PicksToday, PickAction, PickPrice, PickStep } from '../api/picks'
import type { ActionOf } from '../screens/pickSentences'

type Standing = ActionOf<'buy'>['standing']
type Held = ActionOf<'sell'>['held']

export const OCTOBER: PicksMonth = {
  month: '2026-10',
  previous_month: '2026-09',
  schemes_read: 472,
  schemes_expected: 480,
  schemes_compared: 465,
  imported_at: '2026-11-12T09:30:00+05:30',
}

export const PORTFOLIO: PicksPortfolio = {
  holdings_as_of: '2026-11-21',
  groww_synced_at: '2026-11-21T16:30:00+05:30',
  stock_value: '700000.0000',
  budget: '650000.0000',
  kept_value: '50000.0000',
  unpriced: [],
  left_alone: [],
}

export function standing(rank: number, previous: number | null, overrides: Partial<Standing> = {}): Standing {
  return {
    rank,
    previous_rank: previous,
    total_weight_pct: '812.40',
    schemes: 234,
    amcs: 41,
    share_pct: '6.10',
    added: 6,
    increased: 40,
    reduced: 25,
    removed: 6,
    ...overrides,
  }
}

export function price(close: string, high: string | null, low: string | null = null): PickPrice {
  return {
    close,
    close_date: '2026-11-21',
    month_low: high === null ? null : (low ?? close),
    month_high: high,
  }
}

function held(quantity: string, value: string | null): Held {
  return { quantity, average_price: '1200.00', value }
}

function about(name: string, close: PickPrice | null) {
  return {
    isin: `INE${name.replace(/\W/g, '').slice(0, 6).toUpperCase().padEnd(6, 'X')}01`,
    name,
    symbol: name.replace(/\W/g, '').slice(0, 10).toUpperCase(),
    price: close,
    news: [],
    sector: null,
    industry: null,
    step: null,
  }
}

export function buy(name: string, overrides: Partial<ActionOf<'buy'>> = {}): ActionOf<'buy'> {
  return {
    ...about(name, price('1402.00', '1438.60', '1318.00')),
    action: 'buy',
    standing: standing(1, 2),
    target_weight_pct: '10.00',
    uncapped_weight_pct: '10.00',
    target_value: '56080.0000',
    sizing: { kind: 'shares', shares: 39, amount: '54678.0000' },
    ...overrides,
  }
}

export function add(name: string, overrides: Partial<ActionOf<'add'>> = {}): ActionOf<'add'> {
  return {
    ...about(name, price('987.00', '1012.40')),
    action: 'add',
    standing: standing(2, 1, { schemes: 223, added: 2, increased: 50, reduced: 30, removed: 3 }),
    held: held('20', '19740.0000'),
    target_weight_pct: '10.00',
    uncapped_weight_pct: '10.00',
    current_weight_pct: '3.67',
    shares: 43,
    amount: '42441.0000',
    ...overrides,
  }
}

export function trim(name: string, overrides: Partial<ActionOf<'trim'>> = {}): ActionOf<'trim'> {
  return {
    ...about(name, price('1287.00', '1314.00')),
    action: 'trim',
    standing: standing(4, 3, { schemes: 183, added: 4, increased: 50, reduced: 20, removed: 6 }),
    held: held('140', '180180.0000'),
    target_weight_pct: '6.20',
    uncapped_weight_pct: '6.20',
    current_weight_pct: '25.74',
    shares: 84,
    amount: '108108.0000',
    ...overrides,
  }
}

export function hold(name: string, overrides: Partial<ActionOf<'hold'>> = {}): ActionOf<'hold'> {
  return {
    ...about(name, price('1510.00', '1560.00')),
    action: 'hold',
    standing: standing(10, 9, { schemes: 164 }),
    held: held('16', '24160.0000'),
    target_weight_pct: '3.70',
    uncapped_weight_pct: '3.70',
    current_weight_pct: '3.72',
    why: 'within_band',
    ...overrides,
  }
}

export function keep(name: string, overrides: Partial<ActionOf<'keep'>> = {}): ActionOf<'keep'> {
  return {
    ...about(name, price('3420.00', '3600.00')),
    action: 'keep',
    standing: standing(29, 24, { schemes: 98 }),
    held: held('8', '27360.0000'),
    exit_rank: 35,
    ...overrides,
  }
}

export function sell(name: string, overrides: Partial<ActionOf<'sell'>> = {}): ActionOf<'sell'> {
  return {
    ...about(name, price('2410.00', '2530.00', '2355.00')),
    action: 'sell',
    standing: standing(140, 120, { schemes: 48, added: 1, increased: 3, reduced: 12, removed: 4 }),
    held: held('18', '43380.0000'),
    shares: '18',
    current_weight_pct: '6.20',
    exit_rank: 35,
    ...overrides,
  }
}

export function today(actions: PickAction[], overrides: Partial<PicksToday> = {}): PicksToday {
  const count = (kind: PickAction['action']) => actions.filter((action) => action.action === kind).length
  return {
    status: 'ready',
    as_of: '2026-11-24T09:00:00+05:30',
    month: OCTOBER,
    portfolio: PORTFOLIO,
    counts: { sell: count('sell'), trim: count('trim'), buy: count('buy'), add: count('add'), hold: count('hold'), keep: count('keep') },
    actions,
    method: [
      'The list is the 25 Indian stocks that India’s diversified equity funds hold the most.',
      'Buy the picks you do not own, and sell a stock only after it falls below rank 35.',
    ],
    plan: null,
    plan_waiting: 'not_built',
    waiting_for: [],
    match: { pct: '41.20' },
    tracking: { started_on: null },
    ...overrides,
  }
}

/** A plan step: a sale's by default, with its tax worked out and nothing seen in Groww yet. */
export function step(overrides: Partial<PickStep> = {}): PickStep {
  return {
    can_tick: true,
    placed_at: null,
    charges: '23.6000',
    short_gain: '3100.0000',
    long_gain: null,
    tax_refused: null,
    tax_refused_kind: null,
    long_term_on: null,
    long_term_shares: null,
    wait_saves: null,
    expected_quantity: '0',
    plan_price: '2410.00',
    plan_price_day: '2026-11-24',
    cash_after: null,
    groww_quantity: null,
    groww_done: false,
    groww_differs: false,
    shares_left: null,
    split_since: null,
    drift_pct: '0.00',
    ...overrides,
  }
}

/** A buy or add step, sized at the plan's price, with the cash left after it. */
export function buyStep(overrides: Partial<PickStep> = {}): PickStep {
  return step({ charges: '15.4000', short_gain: null, expected_quantity: '39', plan_price: '1402.00', cash_after: '120500.0000', ...overrides })
}

export function plan(overrides: Partial<PicksPlan> = {}): PicksPlan {
  return {
    id: 7,
    month: '2026-10',
    built_at: '2026-11-25T09:40:00+05:30',
    holdings_as_of: '2026-11-24',
    list_changed_on: null,
    rule_changed: false,
    next_list_due: '2026-12-10',
    groww_synced_at: '2026-11-25T09:10:00+05:30',
    trades_through: '2026-11-20',
    sales: '151488.0000',
    sale_charges: '84.2000',
    buys: '97119.0000',
    buy_charges: '31.0000',
    cash: '0.0000',
    cash_stated: false,
    cash_needed: '-54422.2000',
    tax: '6150.0000',
    tax_unestimated: 0,
    tax_refused: null,
    exemption_used: '25000.0000',
    tax_note: null,
    earlier_sales_done: false,
    late_split: [],
    steps_done: 0,
    steps_total: 4,
    ...overrides,
  }
}

/** Today with a current plan: every action carries a step, ticks where it can be placed. */
export function planned(actions: PickAction[], overrides: Partial<PicksToday> = {}): PicksToday {
  const stepped = actions.map((action): PickAction => {
    if (action.step !== null) return action
    switch (action.action) {
      case 'sell':
      case 'trim':
        return { ...action, step: step() }
      case 'buy':
        return { ...action, step: action.sizing.kind === 'shares' ? buyStep() : step({ can_tick: false, charges: null, short_gain: null, expected_quantity: null }) }
      case 'add':
        return { ...action, step: buyStep({ expected_quantity: '63' }) }
      case 'hold':
      case 'keep':
        return { ...action, step: step({ can_tick: false, charges: null, short_gain: null, expected_quantity: null }) }
    }
  })
  return today(stepped, { plan: plan(), plan_waiting: null, tracking: { started_on: '2026-11-25' }, ...overrides })
}

export function pick(rank: number, name: string, overrides: Partial<FundPick> = {}): FundPick {
  return {
    rank,
    previous_rank: rank + 1,
    isin: `INEPICK${String(rank).padStart(3, '0')}`,
    name,
    symbol: null,
    target_weight_pct: '4.00',
    uncapped_weight_pct: '4.00',
    held: false,
    standing: standing(rank, rank + 1),
    price: price('1402.00', '1438.00'),
    ...overrides,
  }
}

export function mover(rank: number, name: string, overrides: Partial<PicksMover> = {}): PicksMover {
  return {
    isin: `INEMOVE${String(rank).padStart(3, '0')}`,
    name,
    symbol: null,
    rank,
    previous_rank: rank + 3,
    net_buyers: 20,
    added: 8,
    increased: 30,
    reduced: 12,
    removed: 6,
    ...overrides,
  }
}

export function fundPicks(overrides: Partial<FundPicks> = {}): FundPicks {
  return {
    month: OCTOBER,
    newer_month: null,
    months: ['2026-10', '2026-09'],
    picks: [
      pick(1, 'ICICI Bank', { previous_rank: 2, target_weight_pct: '10.00', price: price('1402.00', '1438.00') }),
      pick(2, 'HDFC Bank', { previous_rank: 1, target_weight_pct: '10.00', held: true, price: price('987.00', '1012.00') }),
      pick(3, 'Bharti Airtel', { previous_rank: 3, target_weight_pct: '7.50', held: true }),
      pick(4, 'Reliance Industries', { previous_rank: null, target_weight_pct: '6.20', price: null }),
    ],
    entered: [mover(4, 'Reliance Industries', { previous_rank: null })],
    left: [mover(27, 'Tata Steel', { previous_rank: 22 })],
    most_bought: [mover(9, 'Kotak Mahindra Bank', { net_buyers: 42 })],
    most_sold: [mover(10, 'Infosys', { net_buyers: -15, added: 1, increased: 37, reduced: 41, removed: 12 })],
    method: ['The list is the 25 Indian stocks that India’s diversified equity funds hold the most.', 'Every order is at the market, about the last close.'],
    ...overrides,
  }
}

export function fundConviction(overrides: Partial<FundConviction> = {}): FundConviction {
  return {
    month: {
      month: '2026-10',
      previous_month: '2026-09',
      schemes_compared: 580,
      schemes_expected: 589,
      amcs_not_compared: ['Carnelian Mutual Fund', 'Choice Mutual Fund'],
      imported_at: '2026-11-12T09:30:00+05:30',
    },
    stocks: [
      {
        rank: 1,
        isin: 'INE397D01024',
        name: 'Bharti Airtel Limited',
        industry: 'Telecom - Services',
        rise_pct: '93.1200',
        buying_schemes: 78,
        buying_amcs: 32,
        sectoral_buying: 9,
        holders: 310,
        cut: 41,
        first_bought: 6,
        repeat_buying: 12,
        longest_streak: { months: 4, may_be_longer: true },
        largest: {
          scheme: 'Quant Multi Cap Fund',
          amc: 'quant Mutual Fund',
          category: 'Multi Cap',
          previous_weight_pct: '1.4900',
          weight_pct: '8.7800',
          rise_pct: '7.2900',
          shares_change_pct: '405.4000',
        },
        held: true,
      },
    ],
    rule: ['A fund scheme makes a conviction buy when it held a stock the month before, bought more of its shares, and the stock’s share of the scheme rose.'],
    ...overrides,
  }
}

export function convictionStock(): ConvictionStock {
  return {
    month: fundConviction().month,
    isin: 'INE397D01024',
    name: 'Bharti Airtel Limited',
    industry: 'Telecom - Services',
    schemes: [
      {
        scheme: 'Quant Multi Cap Fund',
        amc: 'quant Mutual Fund',
        category: 'Multi Cap',
        diversified: true,
        status: 'increased',
        conviction: true,
        previous_weight_pct: '1.4900',
        weight_pct: '8.7800',
        weight_change_pct: '7.2900',
        shares_change_pct: '405.4000',
        streak: { months: 3, may_be_longer: false },
      },
      {
        scheme: 'HDFC Flexi Cap Fund',
        amc: 'HDFC Mutual Fund',
        category: 'Flexi Cap',
        diversified: true,
        status: 'removed',
        conviction: false,
        previous_weight_pct: '2.1000',
        weight_pct: null,
        weight_change_pct: null,
        shares_change_pct: null,
        streak: null,
      },
    ],
  }
}
