import { useEffect, useState, useSyncExternalStore } from 'react'
import { shownPrice, type Shown, type StoredClose } from '../lib/shownPrice'
import { api } from './client'
import type { components } from './schema'

export type LiveQuote = components['schemas']['QuoteOut']
export type Feed = components['schemas']['FeedOut']
export type LiveEvent =
  | components['schemas']['SnapshotEvent']
  | components['schemas']['QuotesEvent']
  | components['schemas']['FeedEvent']

/** A followed name as the feed keys it: a share or ETF by ISIN, an index by its strip code. */
export type LiveSymbol = `isin:${string}` | `index:${string}`

export interface LiveState {
  quotes: Readonly<Record<string, LiveQuote>>
  /** Null until a snapshot arrives, and again once the stream has failed twice running. */
  feed: Feed | null
}

const EMPTY: LiveState = { quotes: {}, feed: null }
const BACKOFF_MS = [1_000, 2_000, 5_000, 10_000, 30_000, 60_000] as const

let state = EMPTY
let source: EventSource | null = null
let retry: ReturnType<typeof setTimeout> | null = null
// Failed connects since the last snapshot.
let failures = 0
// When the stream last sent anything, and when it was last opened, in epoch milliseconds.
let heardAt = 0
let openedAt = 0
const listeners = new Set<() => void>()
let bookHidden: (() => void) | null = null

/** The app shell sets this to take the portfolio off the page when a snapshot says this browser may not see it. */
export function setBookHiddenHandler(handler: (() => void) | null) {
  bookHidden = handler
}

function publish(next: LiveState) {
  state = next
  for (const listener of listeners) listener()
}

function apply(event: LiveEvent) {
  heardAt = Date.now()
  switch (event.type) {
    case 'snapshot':
      failures = 0
      publish({ quotes: event.quotes, feed: event.feed })
      if (!event.book_visible) bookHidden?.()
      break
    case 'quotes':
      publish({ ...state, quotes: { ...state.quotes, ...event.quotes } })
      break
    case 'feed':
      publish({ ...state, feed: event.feed })
      break
  }
}

function disconnect() {
  source?.close()
  source = null
  if (retry !== null) clearTimeout(retry)
  retry = null
}

function connect() {
  if (source !== null || retry !== null || document.hidden) return
  const opened = new EventSource('/api/live')
  opened.onmessage = (message: MessageEvent<string>) => apply(JSON.parse(message.data) as LiveEvent)
  // EventSource gives up for good on a 401 or a proxy's 502, so every reconnect is ours.
  opened.onerror = () => {
    disconnect()
    // The stream also ends on schedule every 10 minutes, so only a second failure in a row
    // means the feed's state is unknown.
    if (failures > 0 && state.feed !== null) publish({ ...state, feed: null })
    const wait = BACKOFF_MS[Math.min(failures, BACKOFF_MS.length - 1)]
    failures += 1
    retry = setTimeout(() => {
      retry = null
      connect()
    }, wait)
    // A plain request shows whether the session ended: a 401 there sends the app to the login.
    void api.GET('/api/feed').catch(() => undefined)
  }
  source = opened
  openedAt = Date.now()
}

function onVisibility() {
  if (document.hidden) disconnect()
  else connect()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  if (listeners.size === 1) {
    document.addEventListener('visibilitychange', onVisibility)
    connect()
  }
  return () => {
    listeners.delete(listener)
    // Deferred so moving between screens, which unmounts one tile as the next mounts, keeps the
    // stream open.
    queueMicrotask(() => {
      if (listeners.size > 0) return
      document.removeEventListener('visibilitychange', onVisibility)
      disconnect()
      failures = 0
      state = EMPTY
    })
  }
}

/** The feed's latest quote for one name, or null when Redis has none. Re-renders only on its own change. */
export function useLiveQuote(symbol: LiveSymbol): LiveQuote | null {
  return useSyncExternalStore(subscribe, () => state.quotes[symbol] ?? null)
}

/** One day's trading hours, from the stored market calendar. */
export interface Session {
  opens_at: string
  closes_at: string
}

/** What a screen of many names reads: the quotes and the feed's state, both as of `now`. */
export interface LiveView extends LiveState {
  /** Epoch milliseconds. Judge a trade's age by this, not by when the trade arrived. */
  now: number
  /** Whether the market is open at `now`, by the stored calendar. */
  open: boolean
}

/** How often a screen of many names takes new prices. A change of the feed's state is taken at once. */
export const SAMPLE_MS = 2_500
/** While the market is open a live feed sends the indices every second, so this long without a word means the connection hangs. */
const SILENT_MS = 30_000
const REOPEN_MS = 60_000

function isOpen(session: Session | null, now: number): boolean {
  return session !== null && Date.parse(session.opens_at) <= now && now < Date.parse(session.closes_at)
}

function look(session: Session | null): LiveView {
  const now = Date.now()
  const open = isOpen(session, now)
  const silent = session !== null && open && state.feed?.health === 'live' && now - Math.max(heardAt, Date.parse(session.opens_at)) > SILENT_MS
  return { quotes: state.quotes, feed: silent ? null : state.feed, now, open }
}

/** A browser never reports a connection that hangs without closing, so one that `look` found silent is opened again. */
function revive(view: LiveView) {
  if (view.feed !== null || state.feed?.health !== 'live' || source === null || view.now - openedAt <= REOPEN_MS) return
  disconnect()
  connect()
}

/** Every quote with the feed's state and the time, looked at again every `SAMPLE_MS` whether or not anything arrived. */
export function useLiveView(session: Session | null): LiveView {
  const opens = session?.opens_at ?? null
  const closes = session?.closes_at ?? null
  const [view, setView] = useState<LiveView>(() => look(session))
  useEffect(() => {
    const hours = opens === null || closes === null ? null : { opens_at: opens, closes_at: closes }
    const take = () => {
      const next = look(hours)
      setView(next)
      revive(next)
    }
    let feed = state.feed
    const unsubscribe = subscribe(() => {
      if (state.feed === feed) return
      feed = state.feed
      take()
    })
    const timer = setInterval(take, SAMPLE_MS)
    take()
    return () => {
      clearInterval(timer)
      unsubscribe()
    }
  }, [opens, closes])
  return view
}

/**
 * Drops what the stream sent and opens a new one. The api decides as a stream opens whether it
 * may name his holdings, so a lock or an unlock needs a new stream.
 */
export function restartLive() {
  if (listeners.size === 0) return
  disconnect()
  failures = 0
  publish(EMPTY)
  connect()
}

/** The feed's state as of the stream's latest word, or null when it is unknown. */
export function useLiveFeed(): Feed | null {
  return useSyncExternalStore(subscribe, () => state.feed)
}

/** The price a tile shows for a name, from its stored close and the feed's latest quote. */
export function useShownPrice(symbol: LiveSymbol, stored: StoredClose | null): Shown | null {
  return shownPrice(stored, useLiveQuote(symbol), useLiveFeed())
}
