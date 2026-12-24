import { useQuery } from '@tanstack/react-query'
import { useCallback, useSyncExternalStore } from 'react'
import { api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type Today = Schemas['TodayOut']
export type TodayDay = Schemas['TodayDayOut']
export type TodayCall = TodayDay['calls'][number]
export type TodaySell = Schemas['TodaySellOut']
export type TodayTrim = Schemas['TodayTrimOut']
export type TodaySale = TodaySell | TodayTrim
export type TodayBuy = Schemas['TodayBuyOut']
export type TodayHold = Schemas['TodayHoldOut']
export type TodayNoCall = Schemas['TodayNoCallOut']
export type TodayFacts = Schemas['TodayFactsOut']
export type TodayTax = Schemas['TodayTaxOut']
export type TodayHedge = Schemas['TodayHedgeOut']
export type TodaySince = Schemas['TodaySinceOut']
export type DayWaiting = Schemas['DayWaiting']
export type SaleLater = Schemas['SaleLater']
export type BuyLater = Schemas['BuyLater']
export type NoCallWhy = Schemas['NoCallWhy']
export type CallState = Schemas['CallState']
export type TodayProgress = Schemas['TodayProgressOut']
export type TodayMarket = Schemas['TodayMarketOut']
export type Regime = Schemas['Regime']
export type TodayWait = Schemas['TodayWaitOut']

export const TODAY = ['today'] as const

/** A failed read of Today, with the HTTP status, so a screen can tell a locked portfolio from a failed read. */
export class TodayReadFailed extends Error {
  readonly status: number

  constructor(status: number) {
    super(`Today’s calls could not be loaded (HTTP ${status}).`)
    this.status = status
  }
}

/**
 * Read again every five minutes while the page is open, and on focus, so the morning's calls
 * appear once the job builds them and each order shows done once Groww's next sync does.
 */
export function useToday() {
  return useQuery({
    queryKey: TODAY,
    refetchInterval: 5 * 60_000,
    queryFn: async (): Promise<Today> => {
      const { data, response } = await api.GET('/api/today')
      if (!data) throw new TodayReadFailed(response.status)
      return data
    },
  })
}

/** The screens waiting for each closing time, and the one timer they share. */
const closings = new Map<string, { timer: ReturnType<typeof setTimeout>; listeners: Set<() => void> }>()

function onClose(at: string, listener: () => void): () => void {
  let closing = closings.get(at)
  if (closing === undefined) {
    const listeners = new Set<() => void>()
    // The wall clock can be set back under a timer that runs for hours, so a timer that fires
    // before the close waits again for the time left.
    const fire = () => {
      const left = Date.parse(at) - Date.now()
      if (left > 0) {
        entry.timer = setTimeout(fire, left)
        return
      }
      closings.delete(at)
      for (const heard of listeners) heard()
    }
    const entry = { timer: setTimeout(fire, Math.max(0, Date.parse(at) - Date.now())), listeners }
    closing = entry
    closings.set(at, closing)
  }
  const current = closing
  current.listeners.add(listener)
  return () => {
    current.listeners.delete(listener)
    if (current.listeners.size === 0 && closings.get(at) === current) {
      clearTimeout(current.timer)
      closings.delete(at)
    }
  }
}

/**
 * The read with `closed` true from its session's closing time on. A timer shared by every
 * screen that reads Today re-renders them at that instant, so a page left open across the
 * close words nothing as today's after it.
 */
export function useClosing(read: Today | undefined): Today | undefined {
  const at = read !== undefined && !read.closed ? read.closes_at : null
  const subscribe = useCallback((listener: () => void) => (at === null ? () => {} : onClose(at, listener)), [at])
  const passed = useSyncExternalStore(subscribe, () => at !== null && Date.now() >= Date.parse(at))
  return read === undefined || read.closed || !passed ? read : { ...read, closed: true }
}
