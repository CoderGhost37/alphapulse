import type { Position, PositionCall, PositionMarket, PositionPrice, PositionStop, PositionTax, Positions } from '../api/positions'
import { formatInr, formatIstDate, formatIstDateTime, formatIstTime, formatPercent, formatQuantity, istDateOf } from '../lib/format'

/** Every sentence the Positions page shows, one function per sentence. */

export const WORDS = {
  page: 'Positions',
  description:
    'How each stock and ETF you hold has done since you bought it. The calls and stop lines are Today’s, from the last close; a live price only annotates them and never changes a call.',
  loading: 'Loading your positions.',
  failed: 'The positions could not be loaded.',
  empty: 'Groww has not synced any holding yet.',
  portfolio: 'Whole portfolio',
  holdings: 'Each holding',
  holding: 'Holding',
  entry: 'Entry',
  price: 'Price',
  gain: 'Gain',
  today: 'Today',
  versus: 'Against the index',
  stop: 'Stop line',
  call: 'Today’s call',
  longTerm: 'Long-term',
  tax: 'Tax if sold today',
  value: 'Value',
  invested: 'Invested',
  stopsMet: 'Stops met at the close',
  noPrice: 'No price',
  costUnknown: 'Cost not known',
} as const

const VERBS: Record<string, string> = {
  buy: 'Buy more',
  sell: 'Sell',
  trim: 'Trim',
  hold: 'Hold',
  no_call: 'No call',
}

const LATER: Record<string, string> = {
  long_term: 'waits until its young shares are long-term',
  paced: 'paced',
  sector_cap: 'waits: its sector is full',
  above_slot: 'waits: a share costs more than a slot',
  book_full: 'waits: every slot is taken',
  market_down: 'waits: the Nifty 500 is under its 200-day average',
  no_market: 'waits: the Nifty 500’s close is not stored',
  no_cash: 'waits for money',
}

const WHY: Record<string, string> = {
  corporate_action: 'a split, bonus or demerger is pending',
  no_close: 'no close of the session',
  short_history: 'under 200 sessions of prices',
  unranked: 'too little clean history to rank',
}

export function marketLine(read: Positions): string {
  const market: PositionMarket = read.market
  const next = `The next session opens ${formatIstDateTime(market.next_session.opens_at)}.`
  if (market.redis_unreachable) return `The live prices could not be read, so every price is the last close. ${market.open ? '' : next}`.trim()
  if (market.open && market.feed === 'live') return 'The market is open. Prices are live from the feed and refresh every 30 seconds.'
  if (market.open) return 'The market is open, but the feed is not live: prices are the last trade it heard, or the last close.'
  if (market.session === null) return `The market is closed today. Prices are the last close. ${next}`
  return `The market is closed. Prices are the session’s last trade or the last close. ${next}`
}

export function syncedLine(read: Positions): string | null {
  return read.groww_synced_at === null ? null : `Groww synced ${formatIstDateTime(read.groww_synced_at)}`
}

export function callsFromLine(read: Positions): string | null {
  if (read.calls_from === null) return 'No day of Today’s calls is stored yet.'
  if (read.today_waiting === null) return null
  return `Today’s calls for today are not built yet, so the calls and stop lines are from ${formatIstDate(read.calls_from)}.`
}

export function priceLabel(price: PositionPrice): string {
  switch (price.basis) {
    case 'live':
      return `Live · ${formatIstTime(price.traded_at)}`
    case 'last_trade':
      return price.traded_at === null
        ? `Last trade of ${formatIstDate(price.day)}`
        : `Last trade ${formatIstDate(istDateOf(price.traded_at))}, ${formatIstTime(price.traded_at)}`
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
  if (call.later !== null) return LATER[call.later] ?? call.later
  if (call.why !== null) return WHY[call.why] ?? call.why
  return null
}

export function stopLine(stop: PositionStop): string {
  const where = stop.distance.startsWith('-') ? 'under' : 'above'
  const distance = stop.distance.replace(/^-/, '')
  return `${formatInr(distance)} a share (${formatPercent(stop.distance_pct.replace(/^-/, ''))}) ${where} the line at ${formatInr(stop.line)}`
}

export function stopNote(stop: PositionStop): string | null {
  if (stop.met) return `Stop met at the close of ${formatIstDate(stop.session)}: Today sells.`
  if (stop.under_now) return 'Under the line now. The rule reads only the close.'
  return null
}

export function longTermLine(position: Position): string | null {
  const turning = position.turning
  if (turning === null) return null
  const first = turning[0]
  if (first === undefined) return 'All long-term'
  const rest = turning.length > 1 ? ` (+${turning.length - 1} later)` : ''
  return `${formatQuantity(first.quantity)} turn long-term in ${first.days} ${first.days === 1 ? 'day' : 'days'}, on ${formatIstDate(first.on)}${rest}`
}

export function taxLine(tax: PositionTax | null): string {
  if (tax === null) return 'No price, so no estimate.'
  if (tax.tax === null) return tax.refused ?? 'No estimate.'
  return tax.tax.startsWith('-') ? `${formatInr(tax.tax.replace(/^-/, ''))} less tax` : `${formatInr(tax.tax)} tax`
}

export function waitLine(tax: PositionTax | null): string | null {
  if (tax === null || tax.wait_until === null || tax.wait_saves === null) return null
  return `Waiting until ${formatIstDate(tax.wait_until)} saves about ${formatInr(tax.wait_saves)}.`
}

export function totalTaxNote(unestimated: number): string | null {
  if (unestimated === 0) return null
  return `${unestimated} ${unestimated === 1 ? 'sale has' : 'sales have'} no estimate and ${unestimated === 1 ? 'is' : 'are'} left out.`
}

export function withoutEntryNote(count: number): string | null {
  if (count === 0) return null
  return `${count} ${count === 1 ? 'holding has' : 'holdings have'} no known cost and ${count === 1 ? 'is' : 'are'} left out of the gain.`
}

export function versusTitle(index: string): string {
  return `Against the ${index}`
}
