// Every word the Mutual funds screen shows about a goal, a list, a held fund or its verdict.
// The screen draws; this file words. One function per sentence, never a condition in a component.
import type {
  FundBucket,
  FundGoal,
  FundReason,
  FundRule,
  FundVerdict,
  HeldCas,
  HeldFund,
  HeldLock,
  LeftOut,
  RolePart,
  SaleCost,
  ShortlistBucket,
  ShortlistRole,
  WaitFor,
  Why,
} from '../api/mutualFunds'
import { formatIstDate, formatIstMonth, formatPercent, formatQuantity, formatRupees, signOfDecimal } from '../lib/format'

export const WORDS = {
  title: 'Mutual funds',
  lead: 'What the fund rule says about each fund you hold, and the funds it would pick for each goal. You place every order yourself.',
  yourFunds: 'Your funds',
  yourFundsLead: 'Each fund in a folio, the goal it serves, its verdict and why, and what selling it would cost now or later.',
  salesOrder: 'Sales are listed first. Each sale’s tax counts the sales listed above it, both parts of a split included, since they share each year’s tax-free allowance with your shares.',
  casSalesMayBeMissing:
    'The latest CAS statement blocked a scheme, so any sale of it this financial year may be missing from your realised gains. Each tax figure here may then count more of this year’s allowance as unused than is left.',
  goals: 'Your goals',
  goalsLead: 'When you need the money decides which funds suit it. Leave a field empty to use the rule’s default.',
  shortlists: 'Funds for each goal',
  shortlistsLead: 'The rule’s picks among direct growth plans, from stored NAVs and AMFI’s TERs, worked out when read.',
  loadingAdvice: 'Loading your funds.',
  loadingShortlists: 'Working out the fund lists.',
  noFunds: 'No fund in a folio yet',
  noFundsBody: 'Import your mutual fund statement (CAS), or add a fund’s buys to a folio account, on Portfolio, and its verdict shows here.',
  pastReturns: 'Past returns are shown for reference. They are not predictive: in the council’s test they did not foretell the next period’s rank.',
  noneShown: 'No fund passes every test yet.',
  save: 'Save',
  saving: 'Saving',
  assumed: 'assumed',
  emergencyHorizon: 'Any day',
  goal: 'Goal',
  horizon: 'Years until needed',
  amount: 'Amount, ₹',
  notConsideredTitle: 'Not judged yet',
  notConsidered: [
    'Debt funds with credit exposure (ultra short, corporate bond, banking and PSU, and the duration funds), until each fund’s credit quality is stored.',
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

const CORE_ROLES: readonly string[] = ['nifty_50', 'nifty_100', 'nifty_500']

/** How the lists in a part add up: the core index lists are alternatives for one fund. */
export function partNote(part: { part: RolePart; roles: readonly ShortlistRole[] }): string | null {
  const core = part.roles.filter((role) => CORE_ROLES.includes(role.key)).length
  if (core < 2) return null
  return 'The Nifty 50, Nifty 100 and Nifty 500 lists are alternatives for one core index fund: pick one fund from one of them, not one from each.'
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

/** What an optional list offers: alternatives for at most one fund. */
export function optionalNote(role: ShortlistRole): string | null {
  if (!role.optional) return null
  return 'At most one fund of this kind, and only if you want one. The list shows alternatives for that one fund.'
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
      return `Passed: tracks the index itself, not a variant of it, with ${role.months} months of NAVs. Cheapest TER first: funds tracking one index hold the same shares, so cost explains most of the gap between them, though each tracks the index a little differently.`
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
  no_recent_nav: 'no NAV at the latest month end yet',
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
  if (goal.horizon_assumed || goal.horizon_set_on === null) return `${years} (${WORDS.assumed})`
  return `${years}, set on ${formatIstDate(goal.horizon_set_on)}: ${goal.years_left ?? goal.horizon_years} years left. Revisit it once a year.`
}

export function equityLine(goal: FundGoal): string | null {
  if (goal.equity_band_low_pct === null || goal.equity_band_high_pct === null) return null
  return `Equity share: ${formatPercent(goal.equity_band_low_pct, { decimals: 0 })} to ${formatPercent(goal.equity_band_high_pct, { decimals: 0 })} for ${goal.years_left} years left, from the long goal’s index funds. This band is judgment, not evidence.`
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
  return held.peer?.name ?? 'the fund it is compared with'
}

function gap(held: HeldFund): string {
  return held.ter_gap_pct === null ? '' : ` ${formatPercent(held.ter_gap_pct)} a year`
}

function figure(held: HeldFund, key: string): string {
  const value = held.figures[key]
  return value === undefined ? '—' : formatPercent(value)
}

const TWIN_IS_GROWTH =
  'Your plan pays out (IDCW). The direct plan named is the growth option, which keeps its gains in the fund instead of paying them out.'
const DESTINATION_PENDING = 'No fund of its category on this goal’s list passes every test yet, so where to move it is pending.'

/** The latest CAS statement the folio units were checked against, for the Your funds card. */
export function casStatementLine(statementDate: string | null): string {
  return statementDate === null
    ? 'No CAS statement is imported yet, so every unit is as entered on Portfolio.'
    : `Last CAS statement imported: to ${formatIstDate(statementDate)}.`
}

const IMPORT_NEWER = 'Import a newer statement on Portfolio once it is put right.'

const CAS_STATE: Record<Exclude<HeldCas['state'], 'reconciled'>, { what: string; fix: string }> = {
  blocked: {
    what: 'could not import this fund in this folio, so its units here are what an earlier statement or your own entries left and may be out of date',
    fix: IMPORT_NEWER,
  },
  unnamed: {
    what: 'lists a fund in this folio that could not be named, which may be this one, so its units here may be out of date',
    fix: IMPORT_NEWER,
  },
  unlisted: {
    what: 'does not list this fund in this folio, so the registrar shows no units of it there',
    fix: 'If you no longer hold it, enter the redemption or delete its rows on Portfolio; if you do, import a newer statement that lists it.',
  },
  changed: {
    what: 'confirmed other units for its last day than the ledger now holds, so a row was changed, added or deleted after the import',
    fix: 'Put the rows right on Portfolio, or import the statement again.',
  },
  not_recorded: {
    what: 'was imported before the app recorded which funds each statement confirms',
    fix: 'Import the statement again on Portfolio.',
  },
}

function casBlock(held: HeldFund): string {
  const cas = held.cas
  if (cas === null || cas.state === 'reconciled') {
    return 'The latest CAS statement does not confirm its units, so no switch, sale or tax is worked out.'
  }
  const state = CAS_STATE[cas.state]
  const why = cas.reasons.length > 0 ? ` Why: ${cas.reasons.join(' ')}` : ''
  return (
    `The CAS statement to ${formatIstDate(cas.statement_date)} ${state.what}. ` +
    `No switch, sale or tax is worked out until a statement confirms its units.${why} ${state.fix}`
  )
}

/** That realised sales of a blocked scheme may be missing from every tax figure. */
export function casCoverageSentence(advice: { cas_sales_may_be_missing: boolean }): string | null {
  return advice.cas_sales_may_be_missing ? WORDS.casSalesMayBeMissing : null
}

/** That a statement confirmed the units, for a fund the latest import reconciled. */
export function casConfirmedLine(held: HeldFund): string | null {
  return held.cas?.state === 'reconciled' ? `Units match the CAS statement to ${formatIstDate(held.cas.statement_date)}.` : null
}

const REASON: Record<FundReason, (held: HeldFund) => string> = {
  cas_not_reconciled: casBlock,
  unmapped_category: () => 'Its category is not one SEBI names today, so the rule cannot judge it.',
  no_nav: () => 'It has no NAV at the latest month end, so it cannot be judged.',
  lots_do_not_add_up: () => 'Its transactions do not add up, so its units and tax cannot be worked out. Put them right on Portfolio.',
  junk: () => 'It is an unclaimed, IEF or segregated portfolio, not a fund to judge.',
  flat_nav: () => 'Its NAV has not moved for three month ends, so it is a placeholder, not a fund to judge.',
  sectoral_thematic: () => 'A sector or theme fund bets on one part of the market, which no goal needs.',
  credit_risk: () => 'A credit risk fund lends to weaker borrowers for a little more return, which no goal needs.',
  equity_too_soon: (held) =>
    `It holds shares, and its goal has ${held.years_left ?? 'no'} years left: too short to wait out a fall.`,
  regular_plan: (held) => `The regular plan pays a distributor${gap(held)} more than ${peerName(held)}, the direct plan of the same scheme on AMFI’s TER list.`,
  no_direct_twin: () =>
    'It is a regular plan, but no live direct plan of the same scheme and option is found on AMFI’s TER list, so no switch is given.',
  twin_is_growth: () => TWIN_IS_GROWTH,
  credit_not_stored: () => 'It lends to companies, and each fund’s credit quality is not stored yet, so it is not judged.',
  not_judged: () => 'The rule does not judge funds of this category yet.',
  index_unknown: () => 'It tracks an index the rule does not compare, such as an equal-weight or factor index.',
  no_ter: () => 'No TER is stored for it this month, so its cost cannot be compared.',
  no_peer: () => 'No fund tracking its index passes the tests yet, so there is nothing to compare it with.',
  index_dearer: (held) => `It costs${gap(held)} more than ${peerName(held)}, which tracks the same index.`,
  index_cheap_enough: (held) =>
    held.ter_gap_pct === null || signOfDecimal(held.ter_gap_pct, 4) !== 'up'
      ? 'It is the cheapest fund tracking its index.'
      : `It costs${gap(held)} more than ${peerName(held)}, too little to be worth a switch.`,
  short_history: () => 'It has too few whole months of NAVs to rank it among its peers.',
  not_growth: () =>
    'It is not a growth plan, or its option is not stated. A payout plan’s NAV drops at each payout, so its return cannot be ranked against growth plans.',
  few_peers: (held) => `Only ${held.figures.peers ?? 'a few'} funds of its category have enough months of NAVs, too few for a fair rank.`,
  debt_bottom_quartile: (held) =>
    `Its return is in the bottom quarter of its category both over 12 months (${figure(held, 'return_1y')}) and 36 months (${figure(held, 'return_3y')}). In this category, rank has carried from one year to the next.` +
    (held.peer === null ? '' : ` Move it to ${held.peer.name}, the top of this goal’s list.`),
  destination_pending: () => DESTINATION_PENDING,
  debt_rank_fine: (held) =>
    `Its return is not in the bottom quarter of its category on both 12 months (${figure(held, 'return_1y')}) and 36 months (${figure(held, 'return_3y')}).`,
  arbitrage_fits: () => 'An arbitrage fund suits money needed within a few years.',
  active_equity: () => 'An active equity fund is never sold for lagging: past returns did not predict the next period’s rank.',
  elss_no_new_money: () =>
    'Keep its units, but put no new money in: you are on the new tax regime, so an ELSS’s tax deduction is worth nothing to you, and each lot is locked for three years.',
  same_category: (held) => `${peerName(held)} does the same job in this goal at a lower TER, so new money goes there. Nothing is sold.`,
  same_category_return: (held) =>
    `${peerName(held)} does the same job in this goal and earned more over 12 months (${figure(held, 'peer_return_1y')} against ${figure(held, 'return_1y')}), and in this category rank has carried from one year to the next. New money goes there. Nothing is sold.`,
  same_category_larger: (held) =>
    `${peerName(held)} does the same job in this goal at the same TER and is the larger holding. New money goes there. Nothing is sold.`,
  same_category_no_ter: (held) =>
    `${peerName(held)} does the same job in this goal and is the larger holding. A fund of this kind in the goal has no TER on file, so TERs are not compared. New money goes there. Nothing is sold.`,
  same_category_tie: (held) =>
    `${peerName(held)} does the same job in this goal, and nothing compared tells them apart: the holdings are the same size and neither a TER nor a return decided. New money goes to one of them, ${peerName(held)}. Nothing is sold.`,
}

export function reasonSentence(held: HeldFund): string {
  return REASON[held.reason](held)
}

const ALSO: Partial<Record<FundReason, string>> = {
  credit_not_stored: 'A cost switch of the same portfolio. Whether the fund itself suits the goal waits for its credit quality, which is not judged.',
  not_judged: 'Whether the fund itself suits the goal is not judged yet.',
  index_unknown: 'Whether its index suits the goal is not judged.',
  twin_is_growth: TWIN_IS_GROWTH,
  destination_pending: DESTINATION_PENDING,
}

export function alsoSentences(held: HeldFund): string[] {
  return held.also.map((reason) => ALSO[reason]).filter((line): line is string => line !== undefined)
}

// What fell against selling every unit today, as the plan's legs were priced.
const WAIT: Record<WaitFor, string> = {
  lock: 'the first locked units unlock',
  long_term: 'units at a gain have turned long-term and are taxed less',
  exit_load: 'less exit load is due',
  allowance: 'next financial year’s allowance covers part of the gain',
}

function waits(held: HeldFund): string {
  const found = held.when.wait_for.map((item) => WAIT[item])
  return found.length === 0 ? '' : `, when ${found.join(' and ')}`
}

/** When to act on the verdict. */
export function whenSentence(held: HeldFund): string {
  const when = held.when
  switch (when.kind) {
    case 'now':
      return 'Act now.'
    case 'split': {
      const [first, rest] = held.legs
      return `Sell the oldest ${formatQuantity(first?.units)} units now, and the other ${formatQuantity(rest?.units)} on ${formatIstDate(when.on)}${waits(held)}.`
    }
    case 'after':
      return `Sell on ${formatIstDate(when.on)}${waits(held)}, and put no new money in until then.`
    case 'stop_new_money':
      return held.reason === 'debt_bottom_quartile'
        ? 'Put no new money in, and sell once this goal’s list has a fund to move it to.'
        : 'Put no new money in. Nothing needs selling.'
    case 'nothing':
      return held.verdict === 'withheld' ? 'Nothing to do until it can be judged.' : 'Nothing to do.'
    case 'tax_unknown':
      return 'The tax of selling could not be worked out, so no day is given.'
  }
}

const SELLING: readonly FundVerdict[] = ['switch_to_direct', 'replace_cheaper', 'exit_misfit']

/** A verdict that sells stops new money at once, whenever the units are sold. */
export function newMoneySentence(held: HeldFund): string | null {
  if (!SELLING.includes(held.verdict)) return null
  return 'Stop any SIP or new money into this fund now.'
}

export function savingSentence(held: HeldFund): string | null {
  const saving = held.when.saving
  if (saving === null) return null
  return `This saves about ${formatRupees(saving)} in tax and exit load against selling every unit today.`
}

export function stayingSentence(held: HeldFund): string | null {
  const cost = held.when.cost_of_staying
  if (cost === null) return null
  return `Staying costs about ${formatRupees(cost)} over ${held.years_left} years at today’s value.`
}

function units(cost: SaleCost): string {
  return `${formatQuantity(cost.units)} ${cost.units === '1' ? 'unit' : 'units'}`
}

const SOLD: Record<'all' | 'part' | 'rest', (cost: SaleCost) => string> = {
  all: (cost) => `Selling all ${units(cost)} free to sell`,
  part: (cost) => `Selling the oldest ${units(cost)}`,
  rest: (cost) => `Selling the other ${units(cost)}`,
}

/** A sale on one day: the units it sells, what it adds to its year's tax, and the exit load. */
export function costSentence(cost: SaleCost, what: 'all' | 'part' | 'rest' = 'all'): string {
  const tax = cost.tax === null ? 'tax not worked out' : `${formatRupees(cost.tax)} tax`
  const load = cost.load === null ? 'exit load not known' : `${formatRupees(cost.load)} exit load`
  return `${SOLD[what](cost)} on ${formatIstDate(cost.on)}: ${tax}, ${load}.`
}

/** The sales the plan makes, each with its units, day, tax and load; none when it sells today. */
export function legSentences(held: HeldFund): string[] {
  if (held.when.kind === 'split') return held.legs.map((cost, i) => costSentence(cost, i === 0 ? 'part' : 'rest'))
  if (held.when.kind === 'after') return held.legs.map((cost) => costSentence(cost))
  return []
}

/** Locked ELSS units the preview leaves out of a sale. */
export function lockedSentence(cost: SaleCost): string | null {
  if (signOfDecimal(cost.locked_units, 6) !== 'up') return null
  return `${formatQuantity(cost.locked_units)} locked units are left out: they cannot be sold yet.`
}

export function lockLine(lock: HeldLock): string {
  return `${formatQuantity(lock.units)} units locked until ${formatIstDate(lock.until)}`
}

export function costGaps(cost: SaleCost): string[] {
  return [cost.tax_gap, cost.load_gap, cost.profile_note].filter((gap): gap is string => gap !== null)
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
