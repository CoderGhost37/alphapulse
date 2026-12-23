import Big from 'big.js'
import type { BuyLater, DayWaiting, NoCallWhy, SaleLater, TodayBuy, TodayCall, TodayDay, TodayFacts, TodayHedge, TodaySale, TodaySince } from '../api/today'
import { formatAboutInr, formatIstDate, formatIstTime, formatIstWeekdayDate, formatPercent, formatQuantity, formatRupees, formatShares } from '../lib/format'

/** Every sentence Today shows, one function per sentence. */

export const WORDS = {
  loading: 'Loading today’s calls.',
  doToday: 'Do today',
  comingUp: 'Coming up',
  holdings: 'Your holdings',
  since: 'Since the day before',
  whyAndTax: 'Why, and tax',
  why: 'Why',
  market: 'market order',
  quiet: 'Nothing to do today',
  noDay: 'No calls yet',
  hedge: 'Gold and silver',
  hold: 'Hold',
  sell: 'Sell or trim',
  noCall: 'No call',
  done: 'Groww shows it done',
  partly: 'Groww shows part of it done',
} as const

export const VERB_TAG = { sell: 'SELL', trim: 'TRIM', buy: 'BUY' } as const

/** Why today's calls are not built, in his words. */
export const WAITING: Record<DayWaiting, string> = {
  not_trading_day: 'The market is closed today.',
  no_groww_sync: 'Groww has not synced your holdings yet.',
  groww_not_today: 'Groww has not synced your holdings today yet. It syncs at 08:50.',
  incomplete_groww_sync: 'Groww’s latest sync left a holding unsaved, so it is not your whole book.',
  no_prices: 'The previous session’s closing prices are not all stored yet.',
  not_built: 'Everything is in. Today’s calls are built within ten minutes.',
  missed: 'Today’s calls were not built before the last build of the day at 15:30, so there are none today.',
}

/** `The market is closed today. These are the calls of Fri 19 Dec 2026.` */
export function staleLine(waiting: DayWaiting, day: string): string {
  return `${WAITING[waiting]} These are the calls of ${formatIstWeekdayDate(day)}.`
}

function plural(count: number, one: string, many: string = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

export function listed(names: readonly string[], shown = 4): string {
  if (names.length <= shown) {
    return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
  }
  return `${names.slice(0, shown).join(', ')} and ${names.length - shown} more`
}

/** The orders the rule placed today: sales, then buys. */
export function todaysOrders(day: TodayDay): (TodaySale | TodayBuy)[] {
  return day.calls.filter((c): c is TodaySale | TodayBuy => (c.verb === 'sell' || c.verb === 'trim' || c.verb === 'buy') && c.order !== null)
}

/** `Today, Wed 23 Dec 2026: 3 sells`, or for an older day `Mon 22 Dec 2026: 2 sells and 1 buy`. */
export function headline(day: TodayDay, stale: boolean): string {
  const orders = todaysOrders(day)
  if (orders.length === 0) return stale ? `${formatIstWeekdayDate(day.trade_date)}: nothing to do` : WORDS.quiet
  const parts = (['sell', 'trim', 'buy'] as const)
    .map((verb) => [verb, orders.filter((o) => o.verb === verb).length] as const)
    .filter(([, n]) => n > 0)
    .map(([verb, n]) => plural(n, verb))
  const what = parts.length < 2 ? parts.join('') : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
  return `${stale ? '' : 'Today, '}${formatIstWeekdayDate(day.trade_date)}: ${what}`
}

function hedgeValue(hedge: readonly TodayHedge[]): string {
  return hedge.reduce((total, h) => total.plus(h.value ?? '0'), new Big(0)).toString()
}

/** `From Groww at 08:52:00 IST and the close of Tue 22 Dec 2026. Stocks ₹6,13,749, gold and silver ₹85,418. Money freed by sales so far, an estimate: ₹0.` */
export function dataLine(day: TodayDay): string {
  const hedge = day.hedge.length === 0 ? '' : `, gold and silver ${formatRupees(hedgeValue(day.hedge))}`
  return `From Groww at ${formatIstTime(day.groww_synced_at)} and the close of ${formatIstWeekdayDate(day.prices_session)}. Stocks ${formatRupees(day.stock_value)}${hedge}. Money freed by sales so far, an estimate: ${formatRupees(day.freed_cash)}.`
}

/** `At most 3 sales and 2 buys a day. Buys start once Groww shows the money from a sale.` */
export function pacingLine(day: TodayDay): string {
  return `At most ${plural(day.most_sales, 'sale')} and ${plural(day.most_buys, 'buy')} a day. Buys are paid only from money that sales have freed, once Groww shows the sale.`
}

/** `49 of 130`, `all 104`, `36 shares`, or `26 more to your 10` for the rest of a buy. */
export function sharesLine(call: TodaySale | TodayBuy): string {
  if (call.order === null) return ''
  if (call.verb === 'buy') {
    const held = new Big(call.held)
    return held.gt(0) ? `${formatQuantity(String(call.order.shares))} more to your ${formatQuantity(call.held)}` : formatShares(call.order.shares)
  }
  return new Big(call.held).eq(call.order.shares) ? `all ${call.order.shares}` : `${call.order.shares} of ${call.held}`
}

/** `≈ ₹60,500` for a sale; `up to ₹12,109` for a buy at its limit. */
export function amountLine(call: TodaySale | TodayBuy): string {
  if (call.order === null) return ''
  return call.verb === 'buy' ? `up to ${formatAboutInr(call.order.amount)}` : `≈ ${formatAboutInr(call.order.amount)}`
}

/** `market order`, or `limit ₹336.35, today only`. */
export function orderLine(call: TodaySale | TodayBuy): string {
  if (call.order === null) return ''
  if (call.verb === 'buy') return `limit ₹${call.order.limit}, today only`
  return WORDS.market
}

function momentumPhrase(facts: TodayFacts, pool: number): string {
  return facts.rank === null ? `Outside the ${pool} most traded stocks the rule follows` : `Momentum rank ${facts.rank} of ${pool}`
}

function trendPhrase(trend: number): string {
  if (trend > 0) return 'in an uptrend'
  if (trend < 0) return 'below both its 50- and 200-day averages'
  return 'its trend is mixed'
}

/** The one reason a row shows. */
export function rowReason(call: TodaySale | TodayBuy, day: TodayDay): string {
  const lead = `${momentumPhrase(call.facts, day.pool)}, ${trendPhrase(call.facts.trend)}.`
  if (call.verb === 'buy') return new Big(call.held).gt(0) ? `${lead} An earlier buy filled only in part; this buys the rest of the slot.` : lead
  if (call.verb === 'trim') {
    return `Worth more than two slots of ${formatAboutInr(day.slot)}, so it is trimmed to ${formatShares(call.keep)}; it still scores too low to keep it larger.`
  }
  const steps = call.order !== null && new Big(call.held).gt(call.order.shares) ? ' One order sells at most two slots, so the rest goes on later days.' : ''
  return `${lead}${steps}`
}

export type Mark = 'for' | 'against' | 'context'

export interface Reason {
  mark: Mark
  text: string
}

function mark(points: number): Mark {
  return points > 0 ? 'for' : points < 0 ? 'against' : 'context'
}

/** Every reason behind a call, for its expander. Tax comes apart, through `Change`. */
export function reasons(call: TodaySale | TodayBuy, pool: number): Reason[] {
  const f = call.facts
  const found: Reason[] = [
    {
      mark: mark(f.momentum),
      text:
        f.rank === null
          ? `Momentum: outside the ${pool} most traded stocks the rule follows.`
          : `Momentum: rank ${f.rank} of the ${pool} most traded stocks, by 12- and 6-month return for their risk.`,
    },
    { mark: mark(f.trend), text: trendReason(f) },
  ]
  if (f.from_high !== null) {
    const below = new Big(f.from_high).abs()
    found.push({ mark: 'context', text: below.eq(0) ? 'It closed at its 52-week high.' : `It is ${formatPercent(below.toString(), { decimals: 0 })} under its 52-week high.` })
  }
  const funds = fundsReason(f, call.verb === 'buy')
  if (funds !== null) found.push({ mark: 'context', text: funds })
  return found
}

function trendReason(f: TodayFacts): string {
  const close = formatRupees(f.close)
  const ema200 = formatRupees(f.ema200)
  const ema50 = formatRupees(f.ema50)
  const where = new Big(f.close).gt(f.ema200) ? 'over' : 'under'
  const fifty = new Big(f.ema50).gt(f.ema200) ? 'over' : 'under'
  return `Trend: ${close} is ${where} its 200-day average of ${ema200}, and the 50-day average of ${ema50} is ${fifty} it.`
}

function fundsReason(f: TodayFacts, buy: boolean): string | null {
  const held = f.fund_rank === null ? null : `fund managers rank it ${f.fund_rank} by how much they hold`
  const bought = f.conviction_rank === null ? null : `${f.conviction_rank} by how much they kept buying`
  if (held === null && bought === null) return null
  const said = [held, bought].filter(Boolean).join(', and ')
  const effect = buy ? 'It breaks a tie between buys, nothing more.' : 'This does not change the call.'
  return `${said.charAt(0).toUpperCase()}${said.slice(1)}. ${effect}`
}

/** What his own lots say about today's sale, before the gains that `Change` shows. */
export function taxLead(call: TodaySale): string | null {
  if (call.order === null) return null
  if (call.tax === null) return 'No tax figure: your imported trades do not account for the shares Groww shows.'
  return `Oldest shares first, on these ${call.order.shares}:`
}

/** `10 shares wait until 2 Sep 2027, when they turn long-term.` */
export function waitLines(call: TodaySale): string[] {
  if (call.tax === null) return []
  const lines = call.tax.waits.map((w) => `${formatShares(w.quantity)} at a gain ${new Big(w.quantity).eq(1) ? 'waits' : 'wait'} until ${formatIstDate(w.long_term_from)}, when the gain turns long-term.`)
  if (new Big(call.tax.behind).gt(0)) lines.push(`${formatShares(call.tax.behind)} bought after them ${new Big(call.tax.behind).eq(1) ? 'waits' : 'wait'} too, since a demat sells the oldest shares first.`)
  return lines
}

const SALE_LATER: Record<SaleLater, string> = {
  paced: 'waits its turn',
  long_term: 'every share that could go is a young gain that waits to turn long-term',
}

const BUY_LATER: Record<BuyLater, string> = {
  no_cash: 'waits for money from a sale',
  paced: 'waits its turn',
  sector_cap: 'waits: its sector already has five stocks',
  above_slot: 'one share costs more than a slot',
}

/** `HINDCOPPER: waits its turn.` */
export function laterLine(call: TodaySale | TodayBuy): string {
  if (call.verb === 'buy') return `${call.stock.symbol}: ${call.later === null ? '' : BUY_LATER[call.later]}.`
  return `${call.stock.symbol}: ${call.later === null ? '' : SALE_LATER[call.later]}.`
}

export function comingSalesTitle(sales: readonly TodaySale[]): string {
  return `${plural(sales.length, 'more sale')} over the next sessions: ${listed(sales.map((s) => s.stock.symbol))}`
}

export function comingBuysTitle(buys: readonly TodayBuy[]): string {
  return `Buys, first in line: ${listed(buys.map((b) => b.stock.symbol), 5)}`
}

/** `Each is in the top 20 ... About ₹30,700 each (your stocks divided by 20).` */
export function buysAbout(day: TodayDay): string {
  return `Each ranks in the top 20 by momentum and is in an uptrend. Ties go to the stock fund managers hold most. About ${formatAboutInr(day.slot)} each: your stocks and freed money divided by 20.`
}

export const SALES_ABOUT = 'Each keeps its call until it is sold or the reasons change.'

const NO_CALL: Record<NoCallWhy, string> = {
  short_history: 'under 200 days of prices',
  no_close: 'no closing price for the last session',
  corporate_action: 'a split, bonus or demerger is too recent to trust its price or count',
  unranked: 'too little clean history to rank',
}

export interface HoldingsLine {
  label: string
  detail: string
  value: string
}

function sum(values: readonly string[]): string {
  return values.reduce((total, v) => total.plus(v), new Big(0)).toString()
}

/** The four summary lines of Your holdings, each left out when empty. */
export function holdingsLines(day: TodayDay): HoldingsLine[] {
  const lines: HoldingsLine[] = []
  const holds = day.calls.filter((c) => c.verb === 'hold')
  const topped = day.calls.filter((c): c is TodayBuy => c.verb === 'buy' && new Big(c.held).gt(0))
  const kept = [...holds.map((h) => ({ symbol: h.stock.symbol, value: h.value })), ...topped.map((b) => ({ symbol: b.stock.symbol, value: new Big(b.held).times(b.facts.close).toString() }))]
  if (kept.length > 0) {
    lines.push({ label: WORDS.hold, detail: `${plural(kept.length, 'stock')}: ${listed(kept.map((h) => h.symbol), 5)}`, value: sum(kept.map((h) => h.value)) })
  }
  const sales = day.calls.filter((c): c is TodaySale => c.verb === 'sell' || c.verb === 'trim')
  if (sales.length > 0) {
    const placed = sales.filter((s) => s.order !== null).length
    const value = sum(sales.map((s) => new Big(s.held).times(s.facts.close).toString()))
    lines.push({ label: WORDS.sell, detail: `${plural(sales.length, 'stock')}, ${placed} today`, value })
  }
  const none = day.calls.filter((c) => c.verb === 'no_call')
  if (none.length > 0) {
    const why = none.map((n) => `${n.stock.symbol}: ${NO_CALL[n.why]}`).join('; ')
    lines.push({ label: WORDS.noCall, detail: why, value: sum(none.map((n) => n.value ?? '0')) })
  }
  if (day.hedge.length > 0) {
    lines.push({ label: WORDS.hedge, detail: `${listed(day.hedge.map((h) => h.symbol))}: your hedge, no call`, value: hedgeValue(day.hedge) })
  }
  return lines
}

/** `Since Mon 22 Dec 2026: Groww shows TATASTEEL done, RELIANCE partly. ETERNAL joined the buys.` Null when nothing changed. */
export function sinceLine(since: TodaySince | null): string | null {
  if (since === null) return null
  const parts: string[] = []
  if (since.done.length > 0 || since.partly.length > 0) {
    const done = since.done.length > 0 ? `${listed(since.done, 6)} done` : ''
    const partly = since.partly.length > 0 ? `${listed(since.partly, 6)} partly done` : ''
    parts.push(`Groww shows ${[done, partly].filter(Boolean).join(', and ')}.`)
  }
  for (const [verb, group] of [['sell', 'sells'], ['trim', 'trims'], ['buy', 'buys']] as const) {
    const joined = since.new.filter((n) => n.verb === verb).map((n) => n.symbol)
    if (joined.length > 0) parts.push(`${listed(joined, 6)} joined the ${group}.`)
  }
  if (parts.length === 0) return null
  return `Since ${formatIstWeekdayDate(since.previous)}: ${parts.join(' ')}`
}

export const METHOD =
  'How the calls are made: each morning, every stock’s momentum rank (12- and 6-month return for its risk, among the 200 most traded stocks) and its price trend against its 50- and 200-day averages. Buy at rank 1 to 20 in an uptrend; sell when both have turned, or one has turned badly. From June 2006 to November 2026 this rule made 21.5% a year after costs, with a worst fall of 63%, against 20.1% and 75% for Trend 20, with 36 trades a year. One path, survivors only, no dividends: the edge is not proven. Fund managers’ holdings only break a tie between buys. You place every order in Groww.'

export function isSaleOrBuy(call: TodayCall): call is TodaySale | TodayBuy {
  return call.verb === 'sell' || call.verb === 'trim' || call.verb === 'buy'
}
