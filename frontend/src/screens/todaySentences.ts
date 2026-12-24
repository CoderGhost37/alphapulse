import Big from 'big.js'
import type { BuyLater, CallState, DayWaiting, NoCallWhy, Today, TodayBuy, TodayDay, TodayFacts, TodayHedge, TodayHold, TodaySale, TodaySince } from '../api/today'
import { formatAboutInr, formatInr, formatIstClock, formatIstDate, formatIstTime, formatIstWeekdayDate, formatPercent, formatQuantity, formatRupees, formatScore, formatShares, istDateOf } from '../lib/format'
import { DAILY_BACKTEST, DAILY_BACKTEST_LIMITS } from './strategySentences'

/** Every sentence Today shows, one function per sentence. */

export const WORDS = {
  page: 'Today',
  loading: 'Loading today’s calls.',
  doToday: 'Do today',
  sellToday: 'Sell today',
  salesWaiting: 'Sales waiting',
  whatToBuy: 'What to buy',
  since: 'Since the day before',
  howItWorks: 'How this works',
  why: 'Why',
  momentum: 'Momentum',
  trend: 'Trend',
  stock: 'Stock',
  shares: 'Shares',
  amount: 'Amount',
  status: 'Status',
  limit: 'Limit',
  cost: 'Cost',
  slot: 'Money per new stock',
  freed: 'Freed by sales',
  freedNote: 'an estimate',
  stockValue: 'Stock value',
  newStock: 'New',
  topUp: 'Top up',
  showFewer: 'Show fewer',
  close: 'Close',
  details: 'Details',
  nothingToBuy: 'Nothing to buy.',
  buysKey: 'New is a stock you do not hold yet. Top up adds to one you hold.',
  market: 'market order',
  marketOrders: 'Market orders',
  quiet: 'Nothing to do today',
  noDay: 'No calls yet',
  hedge: 'Gold and silver',
  hold: 'Hold',
  noCall: 'No call',
  done: 'Groww shows it done',
  partly: 'Groww shows part of it done',
  unread: 'Today’s calls could not be read yet.',
} as const

export const VERB_TAG = { sell: 'SELL', trim: 'TRIM', buy: 'BUY' } as const

/** Groww's morning sync, as `HH:MM` in IST. */
const GROWW_SYNC = '08:50'

const istClock = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

/** Why today's calls are not built, in his words, at `now`. */
export function waitingText(waiting: DayWaiting, now: Date = new Date()): string {
  if (waiting === 'groww_not_today' && istClock.format(now) < GROWW_SYNC) return `${WAITING.groww_not_today} It syncs at ${GROWW_SYNC}.`
  return WAITING[waiting]
}

const WAITING: Record<DayWaiting, string> = {
  not_trading_day: 'The market is closed today.',
  no_groww_sync: 'Groww has not synced your holdings yet.',
  groww_not_today: 'Groww has not synced your holdings today yet.',
  incomplete_groww_sync: 'Groww’s latest sync left a holding unsaved, so it is not your whole book.',
  no_prices: 'The previous session’s closing prices are not all stored yet.',
  not_built: 'Everything is in. Today’s calls are built within ten minutes.',
  missed: 'Today’s session closed before its calls were built, so there are none today.',
}

/** `The market is closed today. These are the calls of Fri 19 Dec 2026.` With no reason, the session's close, or else that the read that would say is not in. */
export function staleLine(waiting: DayWaiting | null, day: string, closed: boolean, now: Date = new Date()): string {
  // A read kept overnight is closed too, but what is missing then is the morning's read.
  if (waiting === null && closed && day === istDateOf(now)) return closedLine(day)
  return `${waiting === null ? WORDS.unread : waitingText(waiting)} These are the calls of ${formatIstWeekdayDate(day)}.`
}

/** Whether the day shown is today's and its session has closed, as opposed to a read kept overnight. */
export function closedToday(read: Today, now: Date = new Date()): boolean {
  return read.closed && read.day !== null && read.day.trade_date === istDateOf(now)
}

/** `The session of Wed 23 Dec 2026 has closed. What is not done is worked out again the next trading morning.` */
export function closedLine(day: string): string {
  return `The session of ${formatIstWeekdayDate(day)} has closed. What is not done is worked out again the next trading morning.`
}

/**
 * Whether the day shown is surely today's: the read says it is, the read is fresh, its trade
 * date is today's IST date, and its session has not closed. A page left open overnight, or one
 * whose refresh failed, keeps an older read, so nothing in it may be worded as today's.
 */
export function isTodays(read: Today, failed: boolean, now: Date = new Date()): boolean {
  return !failed && read.waiting === null && !read.closed && read.day !== null && read.day.trade_date === istDateOf(now)
}

/** The orders' heading: `Do today`, or `Orders of Tue 22 Dec 2026` for an earlier day. */
export function ordersHeading(day: TodayDay, stale: boolean): string {
  return stale ? `Orders of ${formatIstWeekdayDate(day.trade_date)}` : WORDS.doToday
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

/** The sum of `values`, or null when any is unknown, so an unknown value never reads as ₹0. */
function sum(values: readonly (string | null)[]): string | null {
  if (values.some((v) => v === null)) return null
  return values.reduce((total, v) => total.plus(v ?? '0'), new Big(0)).toString()
}

function hedgeValue(hedge: readonly TodayHedge[]): string | null {
  return sum(hedge.map((h) => h.value))
}

/** `From Groww at 08:50:00 IST and the close of Tue 22 Dec 2026.` */
export function sourceLine(day: TodayDay): string {
  return `From Groww at ${formatIstTime(day.groww_synced_at)} and the close of ${formatIstWeekdayDate(day.prices_session)}.`
}

/** `Closes at 15:30 IST`, or `Closed at 15:30 IST` once the session has. */
export function closingLine(read: Today): string {
  return `${read.closed ? 'Closed' : 'Closes'} at ${formatIstClock(read.closes_at)}`
}

/** `Without JPL, which has no usable price.` Null when every holding has one. */
export function unpricedLine(day: TodayDay): string | null {
  const unpriced = day.calls.filter((c) => c.verb === 'no_call' && c.value === null).map((c) => c.stock.symbol)
  if (unpriced.length === 0) return null
  return `Without ${listed(unpriced)}, which ${unpriced.length === 1 ? 'has' : 'have'} no usable price.`
}

/** The summary's first label: `Today’s orders`, or `Orders of Tue 22 Dec 2026` for an earlier day. */
export function ordersLabel(day: TodayDay, stale: boolean): string {
  return stale ? `Orders of ${formatIstWeekdayDate(day.trade_date)}` : 'Today’s orders'
}

/** `2 sells · 0 buys`, with trims counted apart when there are any. */
export function ordersCount(day: TodayDay): string {
  const orders = todaysOrders(day)
  const count = (verb: string) => orders.filter((o) => o.verb === verb).length
  const trims = count('trim')
  return [plural(count('sell'), 'sell'), ...(trims > 0 ? [plural(trims, 'trim')] : []), plural(count('buy'), 'buy')].join(' · ')
}

/** The sales' heading: `Sell today`, or `Sales of Tue 22 Dec 2026` for an earlier day. */
export function salesHeading(day: TodayDay, stale: boolean): string {
  return stale ? `Sales of ${formatIstWeekdayDate(day.trade_date)}` : WORDS.sellToday
}

/** What Groww shows of an order, in one word or two. */
export const STATUS: Record<CallState, string> = { open: 'Open', partly: 'Part done', done: 'Done' }

/** `From Groww at 08:52:00 IST and the close of Tue 22 Dec 2026. Stocks ₹6,13,749, gold and silver ₹85,418. Money freed by sales so far, an estimate: ₹0.` */
export function dataLine(day: TodayDay): string {
  const hedge = day.hedge.length === 0 ? '' : `, gold and silver ${formatRupees(hedgeValue(day.hedge))}`
  const unpriced = day.calls.filter((c) => c.verb === 'no_call' && c.value === null).map((c) => c.stock.symbol)
  const without = unpriced.length === 0 ? '' : ` without ${listed(unpriced)}, which ${unpriced.length === 1 ? 'has' : 'have'} no usable price`
  return `From Groww at ${formatIstTime(day.groww_synced_at)} and the close of ${formatIstWeekdayDate(day.prices_session)}. Stocks ${formatRupees(day.stock_value)}${without}${hedge}. Money freed by sales so far, an estimate: ${formatRupees(day.freed_cash)}.`
}

/** `At most 3 sales and 2 buys a day. Buys start once Groww shows the money from a sale.` */
export function pacingLine(day: TodayDay): string {
  return `At most ${plural(day.most_sales, 'sale')} and ${plural(day.most_buys, 'buy')} a day. Buys are paid only from money that sales have freed, once Groww shows the sale.`
}

/** The shares of today's order still to place, once Groww shows part of it done; null before. */
function left(call: TodaySale | TodayBuy): number | null {
  return call.progress?.state === 'partly' ? call.progress.left : null
}

/** `49 of 130`, `all 104`, `36 shares`, `26 more to your 10` for the rest of a buy, or `40 more of 100` once Groww shows 60 of an order done. */
export function sharesLine(call: TodaySale | TodayBuy): string {
  if (call.order === null) return ''
  const shares = formatQuantity(String(call.order.shares))
  const rest = left(call)
  if (rest !== null) return `${formatQuantity(String(rest))} more of ${shares}`
  if (call.verb === 'buy') {
    return new Big(call.held).gt(0) ? `${shares} more to your ${formatQuantity(call.held)}` : formatShares(call.order.shares)
  }
  return new Big(call.held).eq(call.order.shares) ? `all ${shares}` : `${shares} of ${formatQuantity(call.held)}`
}

/** `≈ ₹60,500` for a sale at the last close; `up to ₹12,109 before charges` for a buy, its shares at the limit. Once part is done, the shares left. */
export function amountLine(call: TodaySale | TodayBuy): string {
  if (call.order === null) return ''
  const rest = left(call)
  if (call.verb === 'buy') {
    const amount = rest === null ? call.order.amount : new Big(rest).times(call.order.limit).toString()
    return `up to ${formatRupees(amount)} before charges`
  }
  return `≈ ${formatAboutInr(rest === null ? call.order.amount : new Big(rest).times(call.facts.close).toString())}`
}

/** `market order`, or `limit ₹336.35, today only`; `that day only` for an earlier day's. */
export function orderLine(call: TodaySale | TodayBuy, stale = false): string {
  if (call.order === null) return ''
  if (call.verb === 'buy') return `limit ${formatInr(call.order.limit)}, ${stale ? 'that day only' : 'today only'}`
  return WORDS.market
}

function momentumPhrase(facts: TodayFacts, pool: number): string {
  return facts.rank === null ? `Outside the ${pool} most traded stocks the rule follows` : `Momentum rank ${facts.rank} of ${pool}`
}

function trendPhrase(trend: number): string {
  if (trend > 0) return 'in an uptrend: it and its 50-day average are above the 200-day'
  if (trend < 0) return 'in a downtrend: it and its 50-day average are under the 200-day'
  return 'its trend is mixed'
}

function slots(count: number | string): string {
  return `${formatQuantity(String(count))} ${new Big(count).eq(1) ? 'slot' : 'slots'}`
}

/** The shares today's sale leaves of what it wants to sell: those the order cap leaves for later days, and those waiting for young gains to turn long-term. */
function remainder(call: TodaySale): { later: Big; waiting: Big } {
  const wanted = new Big(call.held).minus(call.verb === 'trim' ? call.keep : 0)
  const left = wanted.minus(call.order?.shares ?? 0)
  const held = call.tax === null ? new Big(0) : call.tax.waits.reduce((total, w) => total.plus(w.quantity), new Big(call.tax.behind))
  const waiting = held.gt(left) ? left : held
  return { later: left.minus(waiting), waiting }
}

/** `12 shares wait until young gains turn long-term, the first on 8 Oct 2027.` */
function waitingReason(call: TodaySale, waiting: Big, lead: string): string {
  const first = call.tax?.waits[0]
  const when = first === undefined ? '' : `, the first on ${formatIstDate(first.long_term_from)}`
  return `${lead} ${formatShares(waiting.toString())} ${waiting.eq(1) ? 'waits' : 'wait'} until young gains turn long-term${when}.`
}

/** Why a sale leaves shares: the order cap, young gains, or both, each with its shares. */
function restReason(call: TodaySale, day: TodayDay): string {
  const { later, waiting } = remainder(call)
  const cap = `One order sells at most ${slots(day.order_slots)}`
  if (later.gt(0) && waiting.gt(0)) {
    return ` ${cap}, so ${formatShares(later.toString())} ${later.eq(1) ? 'goes' : 'go'} on later days. ${waitingReason(call, waiting, 'After them,')}`
  }
  if (waiting.gt(0)) return ` ${waitingReason(call, waiting, 'The other')}`
  return later.gt(0) ? ` ${cap}, so the rest goes on later days.` : ''
}

/**
 * Why a buy adds to a holding: the day before's buy of it filled only in part, or he holds
 * under half a slot of it. `You hold ₹6,040 of it, under half a slot; this buys up to one slot.`
 * When the money freed, not the slot, sets the shares, it says the buy adds what that money buys.
 */
function topUp(call: TodayBuy, day: TodayDay): string {
  const money = 'this adds what the money freed by sales buys, up to one slot'
  if (day.since?.partly.includes(call.stock.symbol)) return `An earlier buy filled only in part; ${call.by_money ? money : 'this buys the rest of the slot'}.`
  return `You hold ${formatRupees(new Big(call.held).times(call.facts.close).toString())} of it, under half a slot; ${call.by_money ? money : 'this buys up to one slot'}.`
}

/** The one reason a row shows. */
export function rowReason(call: TodaySale | TodayBuy, day: TodayDay): string {
  const lead = `${momentumPhrase(call.facts, day.pool)}, ${trendPhrase(call.facts.trend)}.`
  if (call.verb === 'buy') return new Big(call.held).gt(0) ? `${lead} ${topUp(call, day)}` : lead
  const rest = restReason(call, day)
  if (call.verb === 'trim') {
    return `Worth more than ${slots(day.trim_slots)} of ${formatAboutInr(day.slot)}, so it is trimmed to ${formatShares(call.keep)}; it still scores too low to keep it larger.${rest}`
  }
  return `${lead}${rest}`
}

export type Mark = 'for' | 'against' | 'context'

export interface Reason {
  mark: Mark
  text: string
  /** The reading behind it, when it adds points to the score. */
  reading?: 'momentum' | 'trend'
}

function mark(points: number): Mark {
  return points > 0 ? 'for' : points < 0 ? 'against' : 'context'
}

/** Every reason behind a call, for its detail. Tax comes apart, through `Change`. */
export function reasons(call: TodaySale | TodayBuy | TodayHold, pool: number): Reason[] {
  const f = call.facts
  const found: Reason[] = [
    {
      mark: mark(f.momentum),
      reading: 'momentum',
      text:
        f.rank === null
          ? `Momentum: outside the ${pool} most traded stocks the rule follows.`
          : `Momentum: rank ${f.rank} of the ${pool} most traded stocks, by 12- and 6-month return for their risk.`,
    },
    { mark: mark(f.trend), reading: 'trend', text: trendReason(f) },
  ]
  if (f.from_high !== null) {
    const below = new Big(f.from_high).abs().round(0, Big.roundHalfUp)
    found.push({ mark: 'context', text: below.eq(0) ? 'It is at its 52-week high.' : `It is ${formatPercent(below.toString(), { decimals: 0 })} under its 52-week high.` })
  }
  const funds = fundsReason(f, call.verb === 'buy')
  if (funds !== null) found.push({ mark: 'context', text: funds })
  return found
}

function against(a: string, b: string): string {
  const cmp = new Big(a).cmp(b)
  return cmp > 0 ? 'above' : cmp < 0 ? 'under' : 'at'
}

/** `Trend: ₹95 is above its 50-day average of ₹90 and under its 200-day average of ₹100; the 50-day is under the 200-day.` */
function trendReason(f: TodayFacts): string {
  const close = formatRupees(f.close)
  return `Trend: ${close} is ${against(f.close, f.ema50)} its 50-day average of ${formatRupees(f.ema50)} and ${against(f.close, f.ema200)} its 200-day average of ${formatRupees(f.ema200)}; the 50-day is ${against(f.ema50, f.ema200)} the 200-day.`
}

function fundsReason(f: TodayFacts, buy: boolean): string | null {
  const held = f.fund_rank === null ? null : `fund managers rank it ${f.fund_rank} by how much they hold`
  const bought = f.conviction_rank === null ? null : `${f.conviction_rank} by how much they kept buying`
  if (held === null && bought === null) return null
  const said = [held, bought].filter(Boolean).join(', and ')
  const context = bought === null ? '' : '; how much they kept buying is context only'
  const effect = buy ? `How much they hold breaks a tie between buys${context}.` : 'This does not change the call.'
  return `${said.charAt(0).toUpperCase()}${said.slice(1)}. ${effect}`
}

/** What his own lots say about today's sale, before the gains that `Change` shows. */
export function taxLead(call: TodaySale): string | null {
  if (call.order === null) return null
  if (call.tax === null) return 'No tax figure: your imported trades do not account for the shares Groww shows.'
  return `Oldest shares first, on these ${formatQuantity(String(call.order.shares))}:`
}

/** `10 shares wait until 2 Sep 2027, when they turn long-term.` */
export function waitLines(call: TodaySale): string[] {
  if (call.tax === null) return []
  const lines = call.tax.waits.map((w) => `${formatShares(w.quantity)} at a gain ${new Big(w.quantity).eq(1) ? 'waits' : 'wait'} until ${formatIstDate(w.long_term_from)}, when the gain turns long-term.`)
  if (new Big(call.tax.behind).gt(0)) lines.push(`${formatShares(call.tax.behind)} bought after them ${new Big(call.tax.behind).eq(1) ? 'waits' : 'wait'} too, since a demat sells the oldest shares first.`)
  return lines
}

function saleLater(call: TodaySale): string {
  if (call.later === 'paced') return 'waits its turn'
  const waits = call.tax?.waits ?? []
  const when = waits.map((w) => `${formatShares(w.quantity)} at a gain from ${formatIstDate(w.long_term_from)}`)
  const behind = call.tax === null ? new Big(0) : new Big(call.tax.behind)
  const gains = when.length === 0 ? '' : `: ${listed(when, 6)}`
  const others = behind.gt(0) ? `; ${formatQuantity(behind.toString())} other ${behind.eq(1) ? 'share waits' : 'shares wait'} too, since a demat sells the oldest shares first` : ''
  return `waits until young gains turn long-term${gains}${others}`
}

function buyLater(call: TodayBuy, later: BuyLater, day: TodayDay): string {
  if (later === 'no_cash') return 'waits for money from a sale'
  if (later === 'paced') return 'waits its turn'
  if (later === 'sector_cap') return `waits: its sector already has ${formatQuantity(String(day.sector_cap))} stocks`
  return new Big(call.share_cost).gt(day.slot) ? 'one share costs more than a slot' : 'the whole shares a slot buys come to under half a slot'
}

/** `waits its turn`, without the stock; empty when it does not wait. */
export function laterReason(call: TodaySale | TodayBuy, day: TodayDay): string {
  if (call.later === null) return ''
  return call.verb === 'buy' ? buyLater(call, call.later, day) : saleLater(call)
}

/** `HINDCOPPER: waits its turn.` */
export function laterLine(call: TodaySale | TodayBuy, day: TodayDay): string {
  if (call.later === null) return `${call.stock.symbol}.`
  return `${call.stock.symbol}: ${laterReason(call, day)}.`
}

/** `1 more sale over the next sessions, in this order`, for sales that wait their turn; `1 sale` when none is placed today. */
export function pacedLine(paced: readonly TodaySale[], placed: number): string {
  return `${plural(paced.length, placed > 0 ? 'more sale' : 'sale')} over the next sessions, in this order`
}

/** `1 waits for young gains to turn long-term`. */
export function longTermLine(sales: readonly TodaySale[]): string {
  return `${sales.length} ${sales.length === 1 ? 'waits' : 'wait'} for young gains to turn long-term`
}

/** Whether a buy is of a stock he holds none of. */
export function isNewStock(call: TodayBuy): boolean {
  return !new Big(call.held).gt(0)
}

/** `New` for a stock he holds none of, `Top up · 10 held` for one he holds. */
export function buyTag(call: TodayBuy): string {
  return isNewStock(call) ? WORDS.newStock : `${WORDS.topUp} · ${formatQuantity(call.held)} held`
}

/** `≈ ₹30,700`: the money for one new stock. */
export function slotLine(day: TodayDay): string {
  return `≈ ${formatAboutInr(day.slot)}`
}

/** `Nothing to sell today.`, or `Nothing to sell on Tue 22 Dec 2026.` for an earlier day. */
export function noSalesLine(day: TodayDay, stale: boolean): string {
  return stale ? `Nothing to sell on ${formatIstWeekdayDate(day.trade_date)}.` : 'Nothing to sell today.'
}

/** `Rank 4`, its momentum rank, or `Unranked` outside the pool. */
export function rankLine(facts: TodayFacts): string {
  return facts.rank === null ? 'Unranked' : `Rank ${facts.rank}`
}

/** `2 wait for money from a sale`, or null when none does. */
export function buysWaiting(buys: readonly TodayBuy[]): string | null {
  const waiting = buys.filter((b) => b.order === null && b.later === 'no_cash').length
  if (waiting === 0) return null
  return `${waiting} ${waiting === 1 ? 'waits' : 'wait'} for money from a sale`
}

/** `Show 10 more`. */
export function showMore(count: number): string {
  return `Show ${count} more`
}

/** `+2`, `−1` or `0`: the points one reading adds to the score. */
export function points(value: number): string {
  return formatScore(String(value))
}

/** `Tax on 49 shares`, or `Tax` for a sale that waits. */
export function taxHeading(call: TodaySale): string {
  return call.order === null ? 'Tax' : `Tax on ${formatShares(call.order.shares)}`
}

/** `Hold 20 shares, worth ₹32,000.` */
export function holdLine(call: TodayHold): string {
  return `Hold ${formatShares(call.held)}, worth ${formatRupees(call.value)}.`
}

/** `RELIANCE, in detail`: the detail panel's name. */
export function detailLabel(symbol: string): string {
  return `${symbol}, in detail`
}

/** `Each ranks in the top 20 ... About ₹30,700 each: your stocks and freed money divided by 20.` */
export function buysAbout(day: TodayDay): string {
  const top = formatQuantity(String(day.buy_rank))
  return `Each ranks in the top ${top} by momentum and is in an uptrend. Ties go to the stock fund managers hold most. About ${formatAboutInr(day.slot)} each: your stocks and freed money divided by ${formatQuantity(String(day.slots))}.`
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
  /** Null when a value in it is unknown, shown as a dash. */
  value: string | null
}

/** The worth of the holds, or null when one is unknown. */
export function holdsValue(holds: readonly TodayHold[]): string | null {
  return sum(holds.map((h) => h.value))
}

/** The holdings with no call, and the gold and silver ETFs, each left out when empty. */
export function otherLines(day: TodayDay): HoldingsLine[] {
  const lines: HoldingsLine[] = []
  const none = day.calls.filter((c) => c.verb === 'no_call')
  if (none.length > 0) {
    const why = none.map((n) => `${n.stock.symbol}: ${NO_CALL[n.why]}`).join('; ')
    lines.push({ label: WORDS.noCall, detail: why, value: sum(none.map((n) => n.value)) })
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

/** How the calls are made, and what the backtest did and did not test. */
export function method(day: TodayDay): string {
  const pct = (value: string) => formatPercent(value, { decimals: 1 })
  const fall = (value: string) => formatPercent(value, { decimals: 0 })
  const b = DAILY_BACKTEST
  return `How the calls are made: each morning, every stock’s momentum rank (12- and 6-month return for its risk, among the ${formatQuantity(String(day.pool))} most traded stocks) and its price trend against its 50- and 200-day averages. Buy at rank 1 to ${formatQuantity(String(day.buy_rank))} in an uptrend; sell when both have turned, or one has turned badly. The backtest tested this signal, the momentum and trend bands: from ${b.from} to ${b.to} it made ${pct(b.cagr)} a year after costs, with a worst fall of ${fall(b.worstFall)}, against ${pct(b.trend20Cagr)} and ${fall(b.trend20WorstFall)} for Trend 20, with ${b.tradesAYear} trades a year. ${DAILY_BACKTEST_LIMITS} Fund managers’ holdings only break a tie between buys. You place every order in Groww.`
}
