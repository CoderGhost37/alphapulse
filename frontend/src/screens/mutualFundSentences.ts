// Every word the Mutual funds screen shows about a goal, a list, a held fund or its verdict.
// The screen draws; this file words. One function per sentence, never a condition in a component.
import type {
  FundBucket,
  FundGoal,
  FundReason,
  FundRule,
  FundVerdict,
  HeldFund,
  LeftOut,
  SaleCost,
  ShortlistBucket,
  ShortlistRole,
  WaitFor,
  Why,
} from '../api/mutualFunds'
import { formatIstDate, formatIstMonth, formatPercent, formatRupees } from '../lib/format'

export const WORDS = {
  title: 'Mutual funds',
  lead: 'What the fund rule says about each fund you hold, and the funds it would pick for each goal. You place every order yourself.',
  yourFunds: 'Your funds',
  yourFundsLead: 'Each fund in a folio, the goal it serves, its verdict and why, and what selling it would cost now or later.',
  goals: 'Your goals',
  goalsLead: 'When you need the money decides which funds suit it. Leave a field empty to use the rule’s default.',
  shortlists: 'Funds for each goal',
  shortlistsLead: 'The rule’s picks among direct growth plans, from stored NAVs and AMFI’s TERs, worked out when read.',
  loadingAdvice: 'Loading your funds.',
  loadingShortlists: 'Working out the fund lists.',
  noFunds: 'No fund in a folio yet',
  noFundsBody: 'Add a fund’s buys to a folio account on Portfolio, and its verdict shows here.',
  pastReturns: 'Past returns are shown for reference. They are not predictive: in the council’s test they did not foretell the next period’s rank.',
  noneShown: 'No fund passes every test yet.',
  save: 'Save',
  saving: 'Saving',
  assumed: 'assumed',
  emergencyHorizon: 'Any day',
  goal: 'Goal',
  horizon: 'Years until needed',
  amount: 'Amount, ₹',
  equityShare: 'Equity share, %',
  notConsideredTitle: 'Not judged yet',
  notConsidered: [
    'Debt funds with credit exposure (corporate bond, banking and PSU, and the duration funds), until each fund’s credit quality is stored.',
    'Hybrid funds other than arbitrage, gold, overseas and other categories the rule does not name.',
    'Overlap between funds, SIP amounts, glide-path dates, AUM and fund managers.',
  ],
} as const

export const BUCKET_LABEL: Record<FundBucket, string> = {
  emergency: 'Emergency',
  short: 'Short term',
  medium: 'Medium term',
  long: 'Long term',
}

/** What a goal is for, with its years from the rule. */
export function bucketPurpose(bucket: ShortlistBucket, rule: FundRule): string {
  const from = bucket.horizon_from
  const below = bucket.horizon_below
  switch (bucket.bucket) {
    case 'emergency':
      return 'Money you may need any day: overnight and liquid funds only.'
    case 'short':
      return `Money needed in under ${below} years: no equity, since under ${rule.equity_floor_years} years is too short to wait out a fall.`
    case 'medium':
      return `Money needed in ${from} to ${below} years: some equity from index funds, the rest kept safe.`
    case 'long':
      return `Money not needed for ${from} years or more: index funds at the core, with small cap and flexi cap if you want them.`
  }
}

const PART_LABEL = { all: null, equity: 'Equity part', safe: 'Safe part' } as const

export function partLabel(part: keyof typeof PART_LABEL): string | null {
  return PART_LABEL[part]
}

const ROLE_LABEL: Record<string, string> = {
  overnight: 'Overnight funds',
  liquid: 'Liquid funds',
  money_market: 'Money market funds',
  arbitrage: 'Arbitrage funds',
  nifty_50: 'Nifty 50 index funds',
  nifty_100: 'Nifty 100 index funds',
  nifty_500: 'Nifty 500 index funds',
  nifty_midcap_150: 'Nifty Midcap 150 index funds',
  small_cap: 'Small cap funds',
  flexi_cap: 'Flexi cap funds',
}

export function roleLabel(role: ShortlistRole): string {
  const label = ROLE_LABEL[role.key] ?? role.key
  return role.optional ? `${label} (optional)` : label
}

function median(role: ShortlistRole): string {
  return role.median_ter_pct === null ? 'its category’s median' : `its category’s median of ${formatPercent(role.median_ter_pct)}`
}

/** Why a fund on this list passed, and how the list is ordered. */
export function roleTest(role: ShortlistRole): string {
  switch (role.ranking) {
    case 'return':
      return (
        `Passed: ${role.months} whole months of NAVs with no month that lost money, and a TER at or below ${median(role)}. ` +
        'Ordered by the last 12 months’ return: debt rank held from one year to the next in the council’s test, because cost and portfolio policy persist.'
      )
    case 'index_cost':
      return `Passed: tracks the index itself, not a variant of it, with ${role.months} months of NAVs. Cheapest TER first: the same index earns the same return before costs.`
    case 'cost':
      return `Passed: ${role.months} whole months of NAVs and a TER at or below ${median(role)}. Cheapest TER first; past returns are never ranked on.`
  }
}

export function awaitingTaxClass(role: ShortlistRole): string | null {
  if (role.awaiting_tax_class.length === 0) return null
  return 'These pass every test but wait for your tax class: an arbitrage fund is taxed as equity only when it holds 65% in Indian shares, which its category does not say. Set it on Settings, under scheme tax classes.'
}

const WHY: Record<Why, string> = {
  junk_name: 'unclaimed, IEF or segregated portfolios',
  flat_nav: 'NAV unchanged for months',
  nav_holes: 'months of NAVs missing',
  short_history: 'too young, or their history is not stored yet',
  no_ter: 'no TER for the month',
  lost_a_month: 'lost money in a month',
  ter_above_median: 'TER above the median',
  tax_class: 'waiting for a tax class',
}

/** What left funds off the list, and how many of those wait for data rather than failed. */
export function leftOutLine(role: ShortlistRole): string | null {
  if (role.left_out.length === 0) return null
  const parts = role.left_out.map((item: LeftOut) => `${item.count} ${WHY[item.why]}`)
  const withheld = role.left_out.filter((item) => item.withheld).reduce((sum, item) => sum + item.count, 0)
  const tail = withheld > 0 ? ` ${withheld} of them wait for data rather than failing a test.` : ''
  return `${role.candidates} candidates, ${role.passed} passed. Left out: ${parts.join(', ')}.${tail}`
}

export function evidenceLine(asOf: string, terMonth: string | null): string {
  const ter = terMonth === null ? 'no complete month of AMFI TERs is stored' : `TERs are AMFI’s for ${formatIstMonth(terMonth)}`
  return `Returns are to ${formatIstDate(asOf)}; ${ter}.`
}

/** The evidence a verdict stands on. */
export function verdictEvidence(asOf: string, terMonth: string | null): string {
  const ter = terMonth === null ? 'no TER month' : `TERs for ${formatIstMonth(terMonth)}`
  return `Judged on NAVs to ${formatIstDate(asOf)} and ${ter}.`
}

export function ruleLine(rule: FundRule): string {
  return `An index fund ${formatPercent(rule.index_ter_gap_pct)} a year dearer than the cheapest same-index fund is replaced. Equity never serves a goal with under ${rule.equity_floor_years} years left.`
}

export function horizonLine(goal: FundGoal): string {
  if (goal.horizon_years === null) return WORDS.emergencyHorizon
  const years = `${goal.horizon_years} years`
  return goal.horizon_assumed ? `${years} (${WORDS.assumed})` : years
}

export function equityLine(goal: FundGoal): string | null {
  if (goal.equity_share_pct !== null) return `Equity share: ${goal.equity_share_pct}%, as you set it.`
  if (goal.equity_band_low_pct === null || goal.equity_band_high_pct === null) return null
  return `Equity share: ${goal.equity_band_low_pct} to ${goal.equity_band_high_pct}% for ${goal.horizon_years} years left, from the long goal’s index funds. This band is judgment, not evidence.`
}

export const VERDICT_LABEL: Record<FundVerdict, string> = {
  keep: 'Keep',
  switch_to_direct: 'Switch to direct',
  replace_cheaper: 'Replace',
  exit_misfit: 'Exit',
  consolidate: 'Stop new money',
  withheld: 'Withheld',
}

function peerName(held: HeldFund): string {
  return held.peer?.name ?? 'its direct plan'
}

function gap(held: HeldFund): string {
  return held.ter_gap_pct === null ? '' : ` ${formatPercent(held.ter_gap_pct)} a year`
}

function figure(held: HeldFund, key: string): string {
  const value = held.figures[key]
  return value === undefined ? '—' : formatPercent(value)
}

const REASON: Record<FundReason, (held: HeldFund) => string> = {
  unmapped_category: () => 'Its category is not one SEBI names today, so the rule cannot judge it.',
  no_nav: () => 'It has no NAV at the latest month end, so it cannot be judged.',
  lots_do_not_add_up: () => 'Its transactions do not add up, so its units and tax cannot be worked out. Put them right on Portfolio.',
  junk: () => 'It is an unclaimed, IEF or segregated portfolio, not a fund to judge.',
  sectoral_thematic: () => 'A sector or theme fund bets on one part of the market, which no goal needs.',
  credit_risk: () => 'A credit risk fund lends to weaker borrowers for a little more return, which no goal needs.',
  equity_too_soon: (held) =>
    `It holds shares, and its goal has ${held.years_left ?? 'no'} years left: too short to wait out a fall.`,
  regular_plan: (held) => `The regular plan pays a distributor${gap(held)} more than ${peerName(held)}, the same fund.`,
  credit_not_stored: () => 'It lends to companies, and each fund’s credit quality is not stored yet, so it is not judged.',
  not_judged: () => 'The rule does not judge funds of this category yet.',
  index_unknown: () => 'It tracks an index the rule does not compare, such as an equal-weight or factor index.',
  no_ter: () => 'No TER is stored for it this month, so its cost cannot be compared.',
  no_peer: () => 'No fund tracking its index passes the tests yet, so there is nothing to compare it with.',
  index_dearer: (held) => `It costs${gap(held)} more than ${peerName(held)}, which tracks the same index.`,
  index_cheap_enough: (held) =>
    held.ter_gap_pct === null || Number(held.ter_gap_pct) <= 0
      ? 'It is the cheapest fund tracking its index.'
      : `It costs${gap(held)} more than ${peerName(held)}, too little to be worth a switch.`,
  short_history: () => 'It has too few whole months of NAVs to rank it among its peers.',
  few_peers: (held) => `Only ${held.figures.peers ?? 'a few'} funds of its category have enough months of NAVs, too few for a fair rank.`,
  debt_bottom_quartile: (held) =>
    `Its return is in the bottom quarter of its category both over 12 months (${figure(held, 'return_1y')}) and 36 months (${figure(held, 'return_3y')}). In this category, rank has carried from one year to the next.`,
  debt_rank_fine: (held) =>
    `Its return is not in the bottom quarter of its category on both 12 months (${figure(held, 'return_1y')}) and 36 months (${figure(held, 'return_3y')}).`,
  arbitrage_fits: () => 'An arbitrage fund suits money needed within a few years.',
  active_equity: () => 'An active equity fund is never sold for lagging: past returns did not predict the next period’s rank.',
  elss_no_new_money: () => 'Keep it, but put no new money in: an index fund does the same job for less.',
  same_category: (held) => `${peerName(held)} does the same job in this goal for less, so new money goes there. Nothing is sold.`,
}

export function reasonSentence(held: HeldFund): string {
  return REASON[held.reason](held)
}

const ALSO: Partial<Record<FundReason, string>> = {
  credit_not_stored: 'Whether the fund itself suits the goal waits for its credit quality.',
  not_judged: 'Whether the fund itself suits the goal is not judged yet.',
  index_unknown: 'Whether its index suits the goal is not judged.',
}

export function alsoSentence(held: HeldFund): string | null {
  return held.also === null ? null : (ALSO[held.also] ?? null)
}

const WAIT: Record<WaitFor, string> = {
  lock: 'the last locked units unlock',
  long_term: 'the last units turn long-term and are taxed less',
  exit_load: 'the exit load falls',
}

/** When to act on the verdict. */
export function whenSentence(held: HeldFund): string {
  const when = held.when
  switch (when.kind) {
    case 'now':
      return 'Act now.'
    case 'after':
      return `Wait until ${formatIstDate(when.on)}, when ${when.wait_for.map((item) => WAIT[item]).join(' and ')}.`
    case 'next_allowance':
      return `Sell from ${formatIstDate(when.on)}, inside next year’s tax-free allowance, and put no new money in until then.`
    case 'stop_new_money':
      return 'Put no new money in. Nothing needs selling.'
    case 'nothing':
      return held.verdict === 'withheld' ? 'Nothing to do until it can be judged.' : 'Nothing to do.'
    case 'tax_unknown':
      return 'The tax of selling could not be worked out, so no day is given.'
  }
}

export function stayingSentence(held: HeldFund): string | null {
  const cost = held.when.cost_of_staying
  if (cost === null) return null
  return `Staying costs about ${formatRupees(cost)} over ${held.years_left} years at today’s value.`
}

/** Selling every unit on one day: what it adds to the year's tax, and the exit load. */
export function costSentence(cost: SaleCost): string {
  const tax = cost.tax === null ? 'tax not worked out' : `${formatRupees(cost.tax)} tax`
  const load = cost.load === null ? 'exit load not counted' : `${formatRupees(cost.load)} exit load`
  return `Selling all on ${formatIstDate(cost.on)}: ${tax}, ${load}.`
}

export function costGaps(cost: SaleCost): string[] {
  return [cost.tax_gap, cost.load_gap].filter((gap): gap is string => gap !== null)
}

export function bucketChoiceLabel(held: HeldFund): string {
  return held.bucket_assumed ? `${BUCKET_LABEL[held.bucket]} (${WORDS.assumed} from its category)` : BUCKET_LABEL[held.bucket]
}

export function heldLine(held: HeldFund): string {
  const plan = held.plan === null ? '' : `${held.plan === 'direct' ? 'Direct' : 'Regular'} plan · `
  return `${plan}Folio ${held.folio}`
}

export function navLine(held: HeldFund): string {
  return held.nav_date === null ? 'No NAV stored' : `NAV of ${formatIstDate(held.nav_date)}`
}
