import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import Big from 'big.js'
import type { TrendCalmAdvice, TrendCalmLeft } from '../api/trendcalm'
import { istDateOf } from '../lib/format'
import {
  REFRESH_FAILED,
  dueLine,
  expiredLine,
  growwWaiting,
  staleInWindow,
  startThen,
  upcomingLine,
  waitingLine,
  windowLine,
} from './trendCalmSentences'

/** What the Trend 20 page and Trend 20 Today share, so the two say the same of one review. */

/** One amount for the rule in this browser: Trend 20 Today reads what the Trend 20 page saves. */
export const BUDGET_KEY = 'alphapulse.trendcalm.budget'
const DEFAULT_BUDGET = '150000'
const BUDGET_PATTERN = /^[0-9]{1,12}(\.[0-9]{1,2})?$/

export function validBudget(value: string): boolean {
  return BUDGET_PATTERN.test(value) && /[1-9]/.test(value)
}

export function savedBudget(): string {
  try {
    const saved = localStorage.getItem(BUDGET_KEY)
    return saved !== null && validBudget(saved) ? saved : DEFAULT_BUDGET
  } catch {
    return DEFAULT_BUDGET
  }
}

/** Today's IST date, read again each minute so a tab left open sees the day change. */
export function useToday(): string {
  const [today, setToday] = useState(() => istDateOf(Date.now()))
  useEffect(() => {
    const timer = setInterval(() => setToday(istDateOf(Date.now())), 60_000)
    return () => clearInterval(timer)
  }, [])
  return today
}

/**
 * Reviews and sizes start and end on IST day boundaries, so a new day reads the page and the
 * advice again together, whatever the last answers said: one day never shows two reviews.
 */
export function useNewDayReadsAgain() {
  const queryClient = useQueryClient()
  const today = useToday()
  const readOn = useRef(today)
  useEffect(() => {
    if (readOn.current === today) return
    readOn.current = today
    void queryClient.invalidateQueries({ queryKey: ['trendcalm'] })
  }, [today, queryClient])
}

export interface AdviceState {
  /** The buys carry sizes he can act on today. */
  sizing: boolean
  /** What his own lots say no longer holds: the sizes' last day passed, or a read failed. */
  stale: boolean
  /** The one line that says where the review stands. */
  lead: string
}

export function adviceState(advice: TrendCalmAdvice, refreshFailed: boolean, today: string): AdviceState {
  // Sizes are good only to their last day, and only while the advice could be read again.
  const expired = advice.sizes_until !== null && today > advice.sizes_until
  const sizing = advice.sizing && !expired && !refreshFailed
  // What his own lots say holds only for the day it was read: a price or a sync can change it.
  const stale = expired || refreshFailed
  let lead: string
  // The header names a wait for the review shown; here only a wait for another review leads.
  if (advice.waiting !== null && advice.waiting.trade_date !== advice.review_date)
    lead = waitingLine(advice.waiting.trade_date, advice.waiting.prices_of)
  else if (advice.upcoming_trade !== null) lead = upcomingLine(advice.upcoming_trade)
  else if (!advice.in_window && advice.next_review <= today) lead = dueLine(advice.next_review)
  else if (!advice.in_window) lead = startThen(advice.next_review)
  else if (advice.groww_waiting === 'stale_groww_sync') lead = staleInWindow(advice.window_ends)
  else if (advice.groww_waiting !== null) lead = growwWaiting(advice.groww_waiting)
  else if (sizing) lead = windowLine(advice.review_date, advice.sizes_until ?? advice.window_ends)
  else if (refreshFailed && advice.sizing) lead = REFRESH_FAILED
  else if (expired && advice.sizes_until !== null) lead = expiredLine(advice.sizes_until)
  else lead = startThen(advice.next_review)
  return { sizing, stale, lead }
}

/** A stock that left whose own lots say to sell none now and keep the rest until it is long-term. */
export function waitsWhole(line: TrendCalmLeft): boolean {
  return line.own !== null && new Big(line.own.sell_now).eq(0) && line.own.waits.length > 0
}

/** A stock that left whose own lots say to sell some shares now and keep others until they are long-term. */
export function waitsPart(line: TrendCalmLeft): boolean {
  return line.own !== null && new Big(line.own.sell_now).gt(0) && line.own.waits.length > 0
}
