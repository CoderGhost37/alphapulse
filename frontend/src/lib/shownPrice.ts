import Big from 'big.js'
import type { Feed, LiveQuote, LiveView } from '../api/live'
import { changeBetween, formatIstDate, formatIstDateTime, formatIstTime, istDateOf, type ChangeBetween } from './format'

/** A name's latest stored daily close. */
export interface StoredClose {
  close: string
  /** The IST session it closed. */
  day: string
}

interface Trade {
  price: string
  tradedAt: string
  /** From the quote's own previous close, never the stored bars, which differ on an ex-date. Null without one. */
  change: ChangeBetween | null
}

export type Shown =
  | { kind: 'close'; price: string; day: string }
  | ({ kind: 'live' } & Trade)
  /** A trade newer than the stored close while the feed is not live. `stale` is set inside the feed's window. */
  | ({ kind: 'last'; stale: { since: string | null } | null } & Trade)

/**
 * The price a tile shows. A quote counts only when its trade is on a later IST day than the
 * stored close, because the quotes in Redis never expire; it is live only while the feed is.
 */
export function shownPrice(stored: StoredClose | null, quote: LiveQuote | null, feed: Feed | null): Shown | null {
  const tradedAt = quote?.traded_at
  if (quote == null || tradedAt == null || (stored !== null && istDateOf(tradedAt) <= stored.day)) {
    return stored && { kind: 'close', price: stored.close, day: stored.day }
  }
  const trade: Trade = {
    price: quote.price,
    tradedAt,
    change: quote.previous_close === null ? null : changeBetween(quote.previous_close, quote.price),
  }
  if (feed?.health === 'live' && feed.status && istDateOf(tradedAt) === istDateOf(feed.status.written_at)) {
    return { kind: 'live', ...trade }
  }
  const inWindow = feed !== null && feed.health !== 'idle'
  return { kind: 'last', ...trade, stale: inWindow ? { since: feed.status?.last_frame_at ?? null } : null }
}

/** What a tile says its price is: `Close of 20 Nov 2026`, `Live · 10:00:00 IST` or `Last trade …`. */
export function shownLabel(shown: Shown): string {
  switch (shown.kind) {
    case 'close':
      return `Close of ${formatIstDate(shown.day)}`
    case 'live':
      return `Live · ${formatIstTime(shown.tradedAt)}`
    case 'last': {
      const last = `Last trade ${formatIstTime(shown.tradedAt)}`
      if (shown.stale === null) return last
      return shown.stale.since === null ? `${last} · feed not live` : `${last} · stale since ${formatIstTime(shown.stale.since)}`
    }
  }
}

/** `shownLabel` for a screen that knows the market's hours: outside them it says so, with the day of the price. */
export function priceLabel(shown: Shown, view: Pick<LiveView, 'now' | 'open'>): string {
  if (!view.open) {
    return shown.kind === 'close' ? `Market closed · close of ${formatIstDate(shown.day)}` : `Market closed · last trade ${formatIstDateTime(shown.tradedAt)}`
  }
  if (shown.kind === 'last' && istDateOf(shown.tradedAt) !== istDateOf(view.now)) return `Last trade ${formatIstDateTime(shown.tradedAt)}`
  return shownLabel(shown)
}

/** NSE's previous close further than this from the stored one, in percent, means a split, bonus or special dividend moved it. */
const SAME_BASIS_PCT = '0.5'

/** Whether a quote and a stored close count the same shares. `unknown` when either has no close to tell by. */
export type Basis = 'same' | 'moved' | 'unknown'

export function basisOf(quote: LiveQuote | null | undefined, close: string): Basis {
  const previous = quote?.previous_close
  const stored = new Big(close)
  if (previous == null || new Big(previous).lte(0) || stored.lte(0)) return 'unknown'
  return new Big(previous).minus(stored).abs().times(100).div(stored).lte(SAME_BASIS_PCT) ? 'same' : 'moved'
}

/** Whether a quote and a stored close are known to compare. Without that no sum may use both. */
export function sameBasis(quote: LiveQuote | null | undefined, close: string): boolean {
  return basisOf(quote, close) === 'same'
}

/** Whether shares trade at `view.now`: the stored calendar and NSE both say so, and the feed is live to hear a halt. */
export function isTrading(view: LiveView): boolean {
  return view.open && view.feed?.health === 'live' && view.feed.status?.nse === 'NORMAL_OPEN'
}

interface OneDay {
  percent: string | null
  reason: string | null
}

/** The 1-day change that goes with the shown price: the stored one for a close, else the quote's. */
export function oneDay(shown: Shown, stored: OneDay | null): OneDay | null {
  if (shown.kind === 'close') return stored
  const percent = shown.change?.percent ?? null
  return { percent, reason: percent === null ? "The feed's quote has no previous close." : null }
}

/** Whether the feed stopped inside its window, so the shown trade may be behind the market. */
export function isStale(shown: Shown): boolean {
  return shown.kind === 'last' && shown.stale !== null
}
