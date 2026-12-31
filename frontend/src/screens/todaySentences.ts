import Big from 'big.js'
import type { BuyLater, CallState, DayWaiting, NoCallWhy, Regime, Today, TodayBuy, TodayDay, TodayFacts, TodayHedge, TodayHold, TodayMarket, TodayNoCall, TodaySale, TodaySince, TodayWait } from '../api/today'
import { formatAboutInr, formatInr, formatIstClock, formatIstDate, formatIstTime, formatIstWeekdayDate, formatPercent, formatQuantity, formatRupees, formatShares, istDateOf, changeBetween, type ChangeBetween } from '../lib/format'
import type { LiveView } from '../api/live'
import type { LiveAlert, Watched } from '../lib/liveAlerts'
import { basisOf, isTrading, priceLabel, sameBasis, shownPrice, type Shown } from '../lib/shownPrice'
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
  levels: 'Levels',
  regime: 'Market',
  cash: 'Cash to deploy today (₹)',
  cashHint: 'Optional. Splits your cash over today’s buys in rank order; it changes no call.',
  stop: 'Stop loss',
  buyWhen: 'Buy when',
  sellWhen: 'Sell when',
  sellPrice: 'Sell price',
  howToSell: 'How to sell',
  slotsTaken: 'Slots taken',
  value: 'Value',
  longTerm: 'Long-term',
  range: 'Daily range',
  stock: 'Stock',
  shares: 'Shares',
  amount: 'Amount',
  status: 'Status',
  limit: 'Buy at',
  orLess: 'or less',
  priceNow: 'Price now',
  alerts: 'Big moves now',
  live: 'now',
  lastTrade: 'at the last trade',
  atClose: 'at the last close',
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

/** When the rule sells, under the sales. A day built before Today v2 says it paced its sales. */
export function salesRule(day: TodayDay): string {
  if (day.rule_version < 2) return 'These calls were made under the rule of that day, which paced its sales a few a day.'
  return `A stock is sold once its rank falls past ${formatQuantity(String(day.hold_rank))}, it leaves the ${formatQuantity(String(day.pool))} most traded, or its trend turns down. Each sale sells every share your lots let go today.`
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
  return `≈ ${formatAboutInr(new Big(rest ?? call.order.shares).times(call.facts.close).toString())}`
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

/** Why a sale leaves shares: young gains, or, in a day built before Today v2, its pacing. */
function restReason(call: TodaySale): string {
  const { later, waiting } = remainder(call)
  if (later.gt(0) && waiting.gt(0)) {
    return ` ${formatShares(later.toString())} ${later.eq(1) ? 'goes' : 'go'} on later days. ${waitingReason(call, waiting, 'After them,')}`
  }
  if (waiting.gt(0)) return ` ${waitingReason(call, waiting, 'The other')}`
  return later.gt(0) ? ' The rest goes on later days.' : ''
}

/** Why Today v2 sells: the rank past the hold rank, out of the pool, or a downtrend. */
function saleWhy(call: TodaySale, day: TodayDay): string {
  if (day.rule_version < 2 || call.verb === 'trim') return ''
  const why = [
    call.facts.rank === null ? `it left the ${formatQuantity(String(day.pool))} most traded` : call.facts.rank > day.hold_rank ? `its rank fell past ${formatQuantity(String(day.hold_rank))}` : null,
    call.facts.trend < 0 ? 'its trend turned down' : null,
  ].filter(Boolean)
  return why.length === 0 ? '' : ` Sold because ${why.join(' and ')}.`
}

/**
 * Why a buy adds to a holding: the day before's buy of it filled only in part, or he holds
 * under half a slot of it. `You hold ₹6,040 of it, under half a slot; this buys up to one slot.`
 */
function topUp(call: TodayBuy, day: TodayDay): string {
  if (day.since?.partly.includes(call.stock.symbol)) return 'An earlier buy filled only in part; this buys the rest of the slot.'
  return `You hold ${formatRupees(new Big(call.held).times(call.facts.close).toString())} of it, under half a slot; this buys up to one slot.`
}

/** The one reason a row shows. */
export function rowReason(call: TodaySale | TodayBuy, day: TodayDay): string {
  const lead = `${momentumPhrase(call.facts, day.pool)}, ${trendPhrase(call.facts.trend)}.`
  if (call.verb === 'buy') return new Big(call.held).gt(0) ? `${lead} ${topUp(call, day)}` : lead
  const rest = restReason(call)
  if (call.verb === 'trim') return `Trimmed to ${formatShares(call.keep)} under the rule of that day, which cut a holding that grew too large.${rest}`
  return `${lead}${saleWhy(call, day)}${rest}`
}

export type Mark = 'for' | 'against' | 'context'

export interface Reason {
  mark: Mark
  text: string
}

/** For a rank the rule buys at, against one past where it sells, else context. */
function rankMark(rank: number | null, day: TodayDay): Mark {
  if (rank === null || rank > day.hold_rank) return 'against'
  return rank <= day.buy_rank ? 'for' : 'context'
}

/** Every reason behind a call, for its detail. Tax comes apart, through `Change`. */
export function reasons(call: TodaySale | TodayBuy | TodayHold, day: TodayDay): Reason[] {
  const f = call.facts
  const pool = formatQuantity(String(day.pool))
  const bands = `Bought at rank ${formatQuantity(String(day.buy_rank))} or better, sold past ${formatQuantity(String(day.hold_rank))}.`
  const found: Reason[] = [
    {
      mark: rankMark(f.rank, day),
      text:
        f.rank === null
          ? `Momentum: outside the ${pool} most traded stocks the rule follows.`
          : `Momentum: rank ${f.rank} of the ${pool} most traded stocks, by 12- and 6-month return for their risk. ${bands}`,
    },
    { mark: f.trend > 0 ? 'for' : f.trend < 0 ? 'against' : 'context', text: trendReason(f) },
  ]
  if (f.from_high !== null) {
    found.push({ mark: 'context', text: `${highReason(f.from_high)}${call.verb === 'buy' ? highMeaning(f.from_high, call.stock.sector) : ''}` })
  }
  const funds = fundsReason(f)
  if (funds !== null) found.push({ mark: 'context', text: funds })
  return found
}

/** `Its last close was 0.4% under its 52-week high.` */
function highReason(fromHigh: string): string {
  const below = new Big(fromHigh).abs().round(1, Big.roundHalfUp)
  return below.eq(0) ? 'It last closed at its 52-week high.' : `Its last close was ${formatPercent(below.toString(), { decimals: 1 })} under its 52-week high.`
}

/** What being within 1% of the high means for a buy: `docs/TODAY-V2.md`, iteration 6. Empty further from it. */
function highMeaning(fromHigh: string, sector: string | null): string {
  if (new Big(fromHigh).abs().gt(1)) return ''
  const banks = sector === 'banks' ? ' There were too few banks near their high to judge them on their own.' : ''
  return ` That is no reason to skip it: in the backtest, skipping stocks within 1% of their high did not reliably improve returns, and buying only stocks within 3% of it made less.${banks}`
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

function fundsReason(f: TodayFacts): string | null {
  const held = f.fund_rank === null ? null : `fund managers rank it ${f.fund_rank} by how much they hold`
  const bought = f.conviction_rank === null ? null : `${f.conviction_rank} by how much they kept buying`
  if (held === null && bought === null) return null
  const said = [held, bought].filter(Boolean).join(', and ')
  return `${said.charAt(0).toUpperCase()}${said.slice(1)}. This is context and does not change the call.`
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
  if (later === 'book_full') return `waits: all ${formatQuantity(String(day.slots))} slots are taken`
  if (later === 'market_down') return 'waits: the Nifty 500 is under its 200-day average'
  if (later === 'no_market') return 'waits: the Nifty 500’s close of the session is not stored'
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

/** What holds every new buy back, for the buys' heading: the market, a full book, or in a day built before Today v2, money. Null when nothing does. */
export function buysWaiting(buys: readonly TodayBuy[], day: TodayDay): string | null {
  const waiting = (later: BuyLater) => buys.filter((b) => b.order === null && b.later === later).length
  if (waiting('market_down') > 0) return 'Market down: no new buys'
  if (waiting('no_market') > 0) return 'No market close: no buys'
  if (waiting('book_full') > 0) {
    // A top-up is of a stock already kept, so only a new stock takes a slot.
    const placed = buys.filter((b) => b.order !== null && isNewStock(b)).length
    const slots = formatQuantity(String(day.slots))
    if (placed > 0) return `Slots full after ${plural(placed, 'new stock')}`
    return `Book full: ${formatQuantity(String(day.kept ?? day.slots))} of ${slots}`
  }
  const money = waiting('no_cash')
  return money === 0 ? null : `${money} ${money === 1 ? 'waits' : 'wait'} for money from a sale`
}

/** `Show 10 more`. */
export function showMore(count: number): string {
  return `Show ${count} more`
}

/** `Tax on 49 shares`, or `Tax` for a sale that waits. */
export function taxHeading(call: TodaySale): string {
  return call.order === null ? 'Tax' : `Tax on ${formatShares(call.order.shares)}`
}

/** `Hold 20 shares, worth ₹32,000.` */
export function holdLine(call: TodayHold): string {
  return `Hold ${formatShares(call.held)}, worth ${formatRupees(call.value)} ${WORDS.atClose}.`
}

/** `RELIANCE, in detail`: the detail panel's name. */
export function detailLabel(symbol: string): string {
  return `${symbol}, in detail`
}

/** `Each ranks in the top 15 ... About ₹51,200 each: your stocks and freed money divided by 12.` */
export function buysAbout(day: TodayDay): string {
  const top = formatQuantity(String(day.buy_rank))
  return `Each ranks in the top ${top} by momentum and is in an uptrend, best rank first. About ${formatAboutInr(day.slot)} each: your stocks and freed money divided by ${formatQuantity(String(day.slots))}. No new stock is bought while the Nifty 500 is under its 200-day average.`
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
export function holdsValue(values: readonly string[]): string | null {
  return sum(values)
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

/** How the calls are made, and what the backtest found. */
export function method(day: TodayDay): string {
  const pct = (value: string) => formatPercent(value, { decimals: 1 })
  const fall = (value: string) => formatPercent(value, { decimals: 0 })
  const n = (value: number) => formatQuantity(String(value))
  const b = DAILY_BACKTEST
  return `How the calls are made: each morning, every stock’s momentum rank (12- and 6-month return for its risk, among the ${n(day.pool)} most traded stocks) and its price trend against its 50- and 200-day averages. Buy at rank 1 to ${n(day.buy_rank)} in an uptrend, one stock a slot, ${n(day.slots)} slots, at most ${n(day.sector_cap)} of a sector; hold until its rank falls past ${n(day.hold_rank)}, it leaves the pool, or its trend turns down. A winner is never trimmed, and a young winner waits to turn long-term. No new stock is bought while the Nifty 500 is under its 200-day average. The stop loss is the 200-day average: once the close and the 50-day are both under it, the stock is sold the next trading day. The backtest of this rule, from ${b.from} to ${b.to}, made ${pct(b.cagr)} a year after costs and tax, with a worst fall of ${fall(b.worstFall)} and ${b.tradesAYear} trades a year; the rule it replaced made ${pct(b.previousCagr)} with a worst fall of ${fall(b.previousWorstFall)}. ${DAILY_BACKTEST_LIMITS} Fund managers’ holdings are context only. You place every order in Groww.`
}

// The market regime

export const REGIME: Record<Regime, string> = { green: 'Green', amber: 'Amber', red: 'Red', unknown: 'Unknown' }

/** What the regime does to the day's buys. */
export function regimeMeaning(market: TodayMarket): string {
  const narrow = `under ${formatPercent(market.breadth_line, { decimals: 0 })} of the pool is over its 50-day average`
  const meaning: Record<Regime, string> = {
    green: 'Buys go on.',
    amber: `Buys go on, but the market is narrow: ${narrow}.`,
    red: 'No new buys while the Nifty 500 is under its 200-day average. Sales and holds go on.',
    unknown: 'No new buys: the Nifty 500’s close of the session is not stored.',
  }
  return meaning[market.regime]
}

/** `Nifty 500 23,410, 4.2% over its 200-day average of 22,470`, or that it is not stored. */
export function niftyLine(market: TodayMarket): string {
  if (market.nifty500 === null || market.nifty500_ema200 === null || market.nifty500_vs_ema_pct === null) return 'Nifty 500: no close of the session stored'
  const gap = new Big(market.nifty500_vs_ema_pct)
  const side = gap.lt(0) ? 'under' : 'over'
  return `Nifty 500 ${formatQuantity(market.nifty500, { decimals: 0 })}, ${formatPercent(gap.abs().toString(), { decimals: 1 })} ${side} its 200-day average of ${formatQuantity(market.nifty500_ema200, { decimals: 0 })}`
}

/** `62.5% of the pool over its 50-day average`, or null when not worked out. */
export function breadthLine(market: TodayMarket): string | null {
  return market.breadth === null ? null : `${formatPercent(market.breadth, { decimals: 1 })} of the pool over its 50-day average`
}

/** `India VIX 13.4 on 20 Nov 2026, context only`, or null when none is stored. */
export function vixLine(market: TodayMarket): string | null {
  if (market.vix === null) return null
  const when = market.vix_day === null ? '' : ` on ${formatIstDate(market.vix_day)}`
  return `India VIX ${formatQuantity(market.vix, { decimals: 1 })}${when}, context only`
}

// Levels: the entry limit, the stop loss and the day's range

/** The stop loss against `from` in percent: `3.6% under`, or `2.1% over` when the price is already under it. */
function gap(pct: string): string {
  const value = new Big(pct)
  return `${formatPercent(value.abs().toString(), { decimals: 1 })} ${value.gt(0) ? 'over' : 'under'}`
}

/** `₹1,180, 9.4% under the close`: the 200-day average, where the trend turns down. */
export function exitLine(facts: TodayFacts): string {
  return `${formatRupees(facts.exit_line)}, ${gap(facts.exit_pct)} the close`
}

/** `₹1,180, 10.3% under the limit`: the fall to the stop loss from a fill. */
export function buyExitLine(call: TodayBuy): string {
  return `${formatRupees(call.facts.exit_line)}, ${gap(call.exit_from_limit_pct)} the limit`
}

/** `−9.4%` for a row: the fall to the stop loss from the close, or from the limit for a buy. */
export function exitShort(call: TodayBuy | TodayHold): string {
  return formatPercent(call.verb === 'buy' ? call.exit_from_limit_pct : call.facts.exit_pct, { decimals: 1, signed: true })
}

/** `₹336.35, today only: 1% over the close, down to NSE's tick.` */
export function limitLine(call: TodayBuy, stale: boolean): string {
  return `${formatInr(call.limit)}, ${stale ? 'that day only' : 'today only'}: 1% over the close, down to NSE’s tick.`
}

/**
 * What the stop loss means, under it in the detail. The backtest sold at the first close after
 * both averages turned, and selling on the price alone made less in each run of it
 * (`docs/TODAY-V2.md`, iteration 3).
 */
export function stopAbout(facts: TodayFacts): string {
  const already = new Big(facts.close).lt(facts.exit_line) ? 'The close is already under it, so the 50-day decides. ' : ''
  return `The 200-day average. ${already}Once a day’s close and the 50-day average (${formatRupees(facts.ema50)} now) are both under it, sell the next trading day. The price can be well under it by then. It moves each day. Do not place it as a stop order: selling on the price alone made less in the backtest.`
}

/** `About ₹8,509 less on 151 shares if sold there, before charges.` Null when no share is bought or the line is not under the limit. */
export function stopLossAmount(call: TodayBuy, allotted: Allotted | null): string | null {
  const shares = allotted?.shares ?? call.order?.shares ?? 0
  const fall = new Big(call.limit).minus(call.facts.exit_line)
  if (shares === 0 || fall.lte(0)) return null
  return `About ${formatRupees(fall.times(shares).toString())} less on ${formatShares(shares)} if sold there, before charges.`
}

// When to place an order, and when a stock is sold

/** `Today until 15:30 IST`, the window to place an order in. */
function untilClose(closesAt: string | null): string {
  return closesAt === null ? 'Today until the close' : `Today until ${formatIstClock(closesAt)}`
}

/** When to place today's sales, over the list. The backtest filled at the session's close. */
export function placeWhen(closesAt: string | null): string {
  return `${untilClose(closesAt)}. The last half hour is closest to the backtest, which used the closing price.`
}

/** When to place today's buys: a limit order cannot pay over its limit, so any time will do. */
export function placeBuyWhen(closesAt: string | null): string {
  return `${untilClose(closesAt)}. Place the limit order any time the market is open: it buys at the limit or less, or not at all.`
}

/** Why the list holds still while its prices move, under the buys. */
export const LIST_HOLDS =
  'Prices update while the market is open. The list and its limits stay the same all day: choosing again at the day’s own close made no difference in the backtest, and choosing earlier in the day cannot be tested.'

/** When to place a buy, and what to do when it does not fill. */
export function buyWhen(closesAt: string | null, stale: boolean): string {
  if (stale) return 'That day only.'
  return `${placeBuyWhen(closesAt)} If it does not fill, drop it: the next trading morning’s calls decide again.`
}

/** When to place a sale. */
export function saleWhen(closesAt: string | null, stale: boolean): string {
  return stale ? 'That day only.' : placeWhen(closesAt)
}

/** `Market order, no limit: about ₹1,235.50 a share (Live · 13:02:14 IST). You get the price at the moment you sell.` */
export function sellPriceLine(shown: Shown, view: LiveView): string {
  return `Market order, no limit: about ${formatInr(shown.price)} a share (${priceLabel(shown, view)}). You get the price at the moment you sell.`
}

// The price now, beside each call

/** The price of a call's stock now: the feed's when it has a trade since the day's close, else that close. */
export function priceNow(call: Priced, day: TodayDay, view: LiveView): Shown {
  const close = { close: call.facts.close, day: day.prices_session }
  return shownPrice(close, view.quotes[`isin:${call.stock.isin}`] ?? null, view.feed) ?? { kind: 'close', price: close.close, day: close.day }
}

/** A call with the close it was made at. */
type Priced = TodaySale | TodayBuy | TodayHold

/** How far the price is from the close the calls and their estimates use. Null at that close, on an earlier day's calls, and unless NSE's previous close shows that the two prices compare. */
export function sinceClose(call: Priced, shown: Shown, view: LiveView, stale: boolean): ChangeBetween | null {
  if (stale || shown.kind === 'close' || !sameBasis(view.quotes[`isin:${call.stock.isin}`], call.facts.close)) return null
  return changeBetween(call.facts.close, shown.price)
}

/** `since the close of ₹1,235.00`, after the change in rupees and percent. */
export function sinceCloseWords(call: Priced): string {
  return `since the close of ${formatInr(call.facts.close)}`
}

/** What that change means for an order, in its detail. */
export function sinceCloseAbout(call: TodaySale | TodayBuy): string {
  if (call.verb === 'buy') return 'The limit and the size come from the last close. The change since then is about how much more or less a share costs now. A fall means you pay less.'
  return 'The amount comes from the last close. The change since then is about how much more or less a share brings now. A rise means you get more.'
}

/** A hold's worth at the price now, or null to show the day's own value. */
export function holdWorthNow(call: TodayHold, shown: Shown, view: LiveView, stale: boolean): string | null {
  return sinceClose(call, shown, view, stale) === null ? null : new Big(call.held).times(shown.price).toString()
}

/** A trade this old may be behind the market, as in a halt or a circuit, so it gives no verdict. */
const FRESH_MS = 2 * 60_000

/** Whether the price now is within a buy's limit: `within`, `above`, or why that cannot be judged. */
export type Verdict = 'within' | 'above' | 'no_trade' | 'ahead' | 'moved' | 'unknown'

/** The verdict on a buy, or null when none is due: it waits or is done, the day is not today's, the market is not open by the calendar and by NSE, or the feed is not live. */
export function buyVerdict(call: TodayBuy, shown: Shown, view: LiveView, stale: boolean): Verdict | null {
  if (stale || call.order === null || call.progress?.state === 'done') return null
  if (!isTrading(view) || shown.kind !== 'live') return null
  const basis = basisOf(view.quotes[`isin:${call.stock.isin}`], call.facts.close)
  if (basis !== 'same') return basis
  const age = view.now - Date.parse(shown.tradedAt)
  if (age < 0) return 'ahead'
  if (age >= FRESH_MS) return 'no_trade'
  return new Big(shown.price).lte(call.order.limit) ? 'within' : 'above'
}

export const VERDICT: Record<Verdict, string> = {
  within: 'Within limit now',
  above: 'Above limit now',
  no_trade: 'No trade in the last 2 minutes: check the price in Groww',
  ahead: 'Its trade time is ahead of this device’s clock: check the price in Groww',
  moved: 'Its previous close changed, as after a split or bonus: do not use this limit today',
  unknown: 'NSE’s previous close is missing, so this limit may be from before a split or bonus: check it in Groww first',
}

/** What to do with the verdict, in the detail. */
export function verdictAbout(call: TodayBuy, verdict: Verdict): string {
  const limit = formatInr(call.limit)
  if (verdict === 'within') return `${VERDICT.within}. The price can move before your order reaches NSE, so an order at ${limit} may still not fill.`
  if (verdict === 'above') return `${VERDICT.above}. An order at ${limit} fills only if the price comes back to it. Do not raise it.`
  return `${VERDICT[verdict]}.`
}

/** `Within limit now: DIVISLAB and ETERNAL. Above limit now: ATHERENERG.` Null when no buy has either verdict. */
export function buysNowLine(verdicts: readonly { symbol: string; verdict: Verdict | null }[]): string | null {
  const parts = (['within', 'above'] as const).flatMap((wanted) => {
    const names = verdicts.filter((v) => v.verdict === wanted).map((v) => v.symbol)
    return names.length === 0 ? [] : [`${VERDICT[wanted]}: ${listed(names, 12)}.`]
  })
  return parts.length === 0 ? null : parts.join(' ')
}

// Big moves while the market is open, on Today and on Holdings

/** Every stock the day has a call for and his gold and silver ETFs, to look for big moves in. */
export function watchedNames(day: TodayDay): Watched[] {
  const calls = day.calls.map((call) => ({ isin: call.stock.isin, symbol: call.stock.symbol, close: call.verb === 'no_call' ? noCallClose(call) : call.facts.close }))
  return [...calls, ...day.hedge.map(({ isin, symbol, close }) => ({ isin, symbol, close }))]
}

/** A no-call holding's close, from its value and count. The api sends no value after a split, bonus or demerger. */
function noCallClose(call: TodayNoCall): string | null {
  const held = new Big(call.held)
  return call.value === null || held.eq(0) ? null : new Big(call.value).div(held).toString()
}

/** What follows a fallen stock's change: `since the previous close, at ₹905.00 (13:02:14 IST)`. */
export function alertPrice(alert: LiveAlert): string {
  return `at ${formatInr(alert.price)} (${formatIstTime(alert.tradedAt)})`
}

export const ALERT_WORDS = { fell: 'since the previous close', upper: 'at its upper circuit limit: few or no sellers, so a buy may not fill', lower: 'at its lower circuit limit: few or no buyers, so a sale may not fill' } as const

export const ALERTS_ABOUT = 'For information only. The calls, sizes and limits stay as they were worked out from the last close.'

/** What sells a stock he buys or holds. Null in a day built before Today v2, whose rule differed. */
export function sellWhen(day: TodayDay): string | null {
  if (day.rule_version < 2) return null
  return `No fixed date and no profit target. Sell on the day Today lists it under Sell: once its rank falls past ${formatQuantity(String(day.hold_rank))}, it leaves the ${formatQuantity(String(day.pool))} most traded, or its stop loss is met. Shares under a year old and at a gain wait until they turn long-term.`
}

/** `Moves ₹24 a day on average (1.9% of the close), context only.` Null without one. */
export function atrLine(facts: TodayFacts): string | null {
  if (facts.atr === null || facts.atr_pct === null) return null
  return `Moves ${formatRupees(facts.atr)} a day on average over 14 days (${formatPercent(facts.atr_pct, { decimals: 1 })} of the close), context only.`
}

/** `A slot less what you hold: ₹51,200, 152 shares at the limit with charges.` Null in a day built before Today v2. */
export function sizeLine(call: TodayBuy): string | null {
  if (call.target === null) return null
  const shares = call.order === null ? '' : `, ${formatShares(call.order.shares)} at the limit with charges`
  return `${isNewStock(call) ? 'One slot' : 'A slot less what you hold'}: ${formatRupees(call.target)}${shares}.`
}

// Long-term dates

/** Whole days from `from` to `to`, both `YYYY-MM-DD`. */
export function daysBetween(from: string, to: string): number {
  const utc = (day: string) => Date.UTC(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8, 10)))
  return Math.round((utc(to) - utc(from)) / 86_400_000)
}

function days(count: number): string {
  return `${formatQuantity(String(count))} ${count === 1 ? 'day' : 'days'}`
}

/** `Shares bought today turn long-term on 24 Dec 2027.` */
export function buyLongTerm(call: TodayBuy, stale: boolean): string {
  return `Shares bought ${stale ? 'that day' : 'today'} turn long-term on ${formatIstDate(call.long_term_from)}.`
}

/** `12 shares long-term from 8 Oct 2027, in 288 days`, one per purchase day. */
function waitPhrases(waits: readonly TodayWait[], from: string): string[] {
  return waits.map((w) => `${formatShares(w.quantity)} long-term from ${formatIstDate(w.long_term_from)}, in ${days(daysBetween(from, w.long_term_from))}`)
}

/** A hold's short-term shares and when each turns long-term; `All long-term.`; or null when his lots do not account for the holding. */
export function holdTaxLine(call: TodayHold, day: TodayDay): string | null {
  if (call.short === null) return null
  if (call.short.length === 0) return 'All long-term.'
  return `Short-term now: ${listed(waitPhrases(call.short, day.trade_date), 6)}.`
}

/** A hold row's long-term note: `LT`, or `LT in 288 days` for its first short-term shares. Null when unknown. */
export function holdTaxShort(call: TodayHold, day: TodayDay): string | null {
  if (call.short === null) return null
  const first = call.short[0]
  return first === undefined ? 'All long-term' : `Long-term in ${days(daysBetween(day.trade_date, first.long_term_from))}`
}

/** The sale's shares sold short-term and the days each was from turning long-term; null when none or unknown. */
export function saleShortLine(call: TodaySale, day: TodayDay): string | null {
  if (call.order === null || call.tax === null || call.tax.short.length === 0) return null
  return `Sold short-term, at 20% on a gain: ${listed(waitPhrases(call.tax.short, day.trade_date), 6)}.`
}

/** A sale row's tax note: `all long-term`, `30 short-term`, or null when his lots do not account for it. */
export function saleTaxShort(call: TodaySale): string | null {
  if (call.order === null || call.tax === null) return null
  const short = call.tax.short.reduce((total, w) => total.plus(w.quantity), new Big(0))
  return short.eq(0) ? 'all long-term' : `${formatQuantity(short.toString())} short-term`
}

// Cash to deploy

/** The cash he typed as a decimal string, or null when it is empty or not a sum of rupees. */
export function parseCash(text: string): string | null {
  const plain = text.replace(/[,\s₹]/g, '')
  if (!/^\d+(\.\d{1,2})?$/.test(plain)) return null
  return new Big(plain).gt(0) ? new Big(plain).toString() : null
}

export interface Allotted {
  shares: number
  /** The shares at one share's cost at the limit with its charges. */
  amount: string
  /** The shares the rule's order asks for, still to place. */
  wanted: number
}

export interface Allocation {
  buys: Map<string, Allotted>
  spent: string
  left: string
  /** Every placed buy got all its shares. */
  covered: boolean
}

/**
 * His cash over today's placed buys in the rule's order, each up to the shares its order still
 * asks for, at one share's cost at the limit with charges. A buy the cash left cannot pay one
 * share of gets none, and a cheaper buy after it may still get some. It changes no call.
 */
export function allocate(buys: readonly TodayBuy[], cash: string): Allocation {
  const found = new Map<string, Allotted>()
  let left = new Big(cash)
  let covered = true
  for (const call of buys) {
    if (call.order === null || call.progress?.state === 'done') continue
    const wanted = (call.progress?.state === 'partly' ? call.progress.left : null) ?? call.order.shares
    const cost = new Big(call.share_cost)
    const fits = Number(left.div(cost).round(0, Big.roundDown).toFixed(0))
    const shares = Math.min(wanted, fits)
    const amount = cost.times(shares)
    left = left.minus(amount)
    if (shares < wanted) covered = false
    found.set(call.stock.isin, { shares, amount: amount.toString(), wanted })
  }
  return { buys: found, spent: new Big(cash).minus(left).toString(), left: left.toString(), covered }
}

/** `Enough for every buy, ₹4,210 left.`, or how far it goes. */
export function cashLine(allocation: Allocation): string {
  const left = formatRupees(allocation.left, { round: 'down' })
  if (allocation.buys.size === 0) return 'No buy is placed today.'
  if (allocation.covered) return `Enough for every buy, about ${left} left.`
  return `About ${formatRupees(allocation.spent)} goes to the buys in rank order, ${left} left; a buy further down gets fewer shares or none.`
}

/** `20 of 152 shares`, or `none: no cash left for it`. */
export function allottedLine(allotted: Allotted): string {
  if (allotted.shares === 0) return 'none: no cash left for it'
  return allotted.shares === allotted.wanted ? formatShares(allotted.shares) : `${formatQuantity(String(allotted.shares))} of ${formatShares(allotted.wanted)}`
}

/** `₹6,735 with charges` for the cash a buy takes. */
export function allottedAmount(allotted: Allotted): string {
  return `${formatRupees(allotted.amount)} with charges`
}

/** `9 of 12`: the stocks he keeps after today's sales, against the slots. Null before Today v2. */
export function slotsTakenLine(day: TodayDay): string | null {
  return day.kept === null ? null : `${formatQuantity(String(day.kept))} of ${formatQuantity(String(day.slots))}`
}
