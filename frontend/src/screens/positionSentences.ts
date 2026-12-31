import type { Position, PositionCall, PositionPrice, PositionStop, PositionTax, Positions, PositionVersus } from '../api/positions'
import type { BuyLater, CallState, NoCallWhy, SaleLater } from '../api/today'
import { formatInr, formatIstDate, formatIstDateTime, formatIstTime, formatPercent, formatQuantity } from '../lib/format'
import { waitingText } from './todaySentences'

/** Every sentence the Positions page shows, one function per sentence. */

export const WORDS = {
  page: 'Positions',
  description:
    'How each stock and ETF you hold has done since you bought it. The calls and stop lines are Today’s, from the last close; a live price only annotates them and never changes a call.',
  loading: 'Loading your positions.',
  failed: 'Your positions could not be loaded.',
  locked: 'The portfolio is locked. Unlock it to see your positions.',
  empty: 'Groww has not synced any holding yet.',
  portfolio: 'Whole portfolio',
  holdings: 'Each holding',
  holding: 'Holding',
  entry: 'Entry',
  price: 'Price',
  gain: 'Gain',
  dayChange: 'Day change',
  versus: 'Against the index since you bought',
  stop: 'Stop line',
  call: 'Today’s call',
  longTerm: 'Long-term',
  tax: 'Tax if sold today',
  value: 'Value',
  invested: 'Invested',
  stopsMet: 'Stops met at the close',
  stopMet: 'Stop met',
  noPrice: 'No price',
  noValue: 'No value',
  notKnown: 'Not known',
  none: '—',
  costUnknown: 'Cost not known',
} as const

const VERBS: Record<PositionCall['verb'], string> = { buy: 'Buy', sell: 'Sell', trim: 'Trim', hold: 'Hold', no_call: 'No call' }

const LATER: Record<SaleLater | BuyLater, string> = {
  long_term: 'The sale waits until its young shares are long-term.',
  paced: 'It waits for a later day.',
  sector_cap: 'The buy waits: its sector is full.',
  above_slot: 'The buy waits: a share costs too much for a slot.',
  book_full: 'The buy waits: every slot is taken.',
  market_down: 'The buy waits: the Nifty 500 is under its 200-day average.',
  no_market: 'The buy waits: the Nifty 500’s close is not stored.',
  no_cash: 'The buy waits for money.',
}

const WHY: Record<NoCallWhy, string> = {
  corporate_action: 'A split, bonus or demerger is pending or recent.',
  no_close: 'No close of the session is stored.',
  short_history: 'Under 200 sessions of prices.',
  unranked: 'Too little clean history to rank.',
}

const STATE: Record<CallState, string | null> = {
  open: null,
  partly: 'Groww shows this order partly done.',
  done: 'Groww shows this order done.',
}

export function marketLine(read: Positions): string {
  const market = read.market
  const next = `The next session opens ${formatIstDateTime(market.next_opens_at)}.`
  if (market.redis_unreachable) return `Live prices could not be read, so every price is a stored close.${market.open ? '' : ` ${next}`}`
  if (market.open && market.feed === 'live') return 'The market is open. Prices are live from the feed and refresh every 30 seconds.'
  if (market.open) return 'The market is open, but the feed is not live: each price is its last trade or its last close.'
  return `The market is ${market.trading_day ? 'closed' : 'closed today'}. Each price is its last trade or its last close. ${next}`
}

/** In place of the market's state when the last refresh failed or waits for a connection: what is on screen may be from another day. */
export function staleLine(readAt: number): string {
  return `These figures were read ${formatIstDateTime(new Date(readAt).toISOString())} and could not be refreshed since. “Now” and “today” below mean then.`
}

export function staleCallsLine(read: Positions): string | null {
  return read.calls_from === null ? null : `The calls and stop lines are of ${formatIstDate(read.calls_from)}.`
}

/** A reading that could not be refreshed: no price of it is live any more. */
export function notLive(position: Position): Position {
  if (position.price?.basis !== 'live') return position
  return { ...position, price: { ...position.price, basis: 'last_trade' } }
}

export function syncedLine(read: Positions): string | null {
  return read.groww_synced_at === null ? null : `Groww synced ${formatIstDateTime(read.groww_synced_at)}`
}

export function incompleteLine(read: Positions): string | null {
  return read.incomplete_sync ? waitingText('incomplete_groww_sync') : null
}

export function callsFromLine(read: Positions): string | null {
  if (read.calls_from === null) return 'No day of Today’s calls is stored yet.'
  if (read.today_waiting === null) return null
  // The incomplete sync has its own line.
  const why = read.incomplete_sync && read.today_waiting === 'incomplete_groww_sync' ? '' : `${waitingText(read.today_waiting)} `
  return `${why}The calls and stop lines are of ${formatIstDate(read.calls_from)}.`
}

export function priceLabel(price: PositionPrice): string {
  switch (price.basis) {
    case 'live':
      return `Live · ${formatIstTime(price.traded_at)}`
    case 'last_trade':
      return `Last trade ${formatIstDate(price.day)}, ${formatIstTime(price.traded_at)}`
    case 'close':
      return `Close of ${formatIstDate(price.day)}`
  }
}

export function averageLine(position: Position): string | null {
  const entry = position.entry
  return entry === null ? null : `Avg ${formatInr(entry.average_price)} · ${formatQuantity(entry.quantity)} shares`
}

export function buysLine(position: Position): string | null {
  const entry = position.entry
  if (entry === null) return null
  return entry.buys.map((buy) => `${formatQuantity(buy.quantity)} on ${formatIstDate(buy.on)}`).join(', ')
}

export function sharesLine(position: Position): string {
  return `${formatQuantity(position.quantity)} shares at Groww`
}

export function callLabel(call: PositionCall): string {
  const verb = VERBS[call.verb] ?? call.verb
  return call.rank === null ? verb : `${verb} · rank ${call.rank}`
}

export function callNote(call: PositionCall): string | null {
  if (call.later !== null) return LATER[call.later]
  if (call.why !== null) return WHY[call.why]
  return call.state === null ? null : STATE[call.state]
}

export function stopLine(stop: PositionStop): string {
  const where = stop.distance.startsWith('-') ? 'under' : 'above'
  const distance = stop.distance.replace(/^-/, '')
  return `${formatInr(distance)} a share (${formatPercent(stop.distance_pct.replace(/^-/, ''))}) ${where} the line at ${formatInr(stop.line)}`
}

export function stopNote(stop: PositionStop): string | null {
  if (stop.met) return `Stop met at the close of ${formatIstDate(stop.session)}.`
  if (stop.under_now) return 'Under the line now. The rule reads only the close.'
  return null
}

export function longTermLine(position: Position): string | null {
  const turning = position.turning
  if (turning === null) return null
  const [first, ...later] = turning
  if (first === undefined) return 'All long-term'
  const next = `${formatQuantity(first.quantity)} turn long-term in ${first.days} ${first.days === 1 ? 'day' : 'days'}, on ${formatIstDate(first.on)}`
  return [next, ...later.map((part) => `${formatQuantity(part.quantity)} on ${formatIstDate(part.on)}`)].join('; ')
}

export function taxLine(tax: PositionTax): string {
  if (tax.tax === null) return WORDS.notKnown
  return tax.tax.startsWith('-') ? `${formatInr(tax.tax.slice(1))} less tax` : formatInr(tax.tax)
}

/** What a total leaves out, or null when it covers every holding. */
export function leftOutNote(count: number, total: number): string | null {
  return count === 0 ? null : `${count} of ${total} holdings left out: not known.`
}

export function stopsNote(count: number, total: number): string | null {
  return count === 0 ? null : `${count} of ${total} holdings have no stop line.`
}

export function dayChangeNote(read: Positions): string | null {
  const { day_change_of: of, day_change_left_out: count } = read.totals
  if (of === null) return 'No holding has a day’s change to show.'
  return [`Of ${formatIstDate(of)}.`, leftOutNote(count, read.positions.length)].filter((part) => part !== null).join(' ')
}

export function versusNote(found: PositionVersus): string | null {
  return found.as_of === null ? found.reason : `At the close of ${formatIstDate(found.as_of)}`
}

export function versusTitle(index: string): string {
  return `Against the ${index}`
}
