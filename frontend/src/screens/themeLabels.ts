import type { ThemeDetails } from '../api/themes'
import { formatScore } from '../lib/format'

export type Geography = ThemeDetails['geography']
export type Driver = ThemeDetails['driver']
export type Direction = ThemeDetails['direction']
export type Horizon = ThemeDetails['horizon']
export type Stage = ThemeDetails['stage']

export const GEOGRAPHY: Record<Geography, string> = { global: 'Global', india: 'India' }
export const DRIVER: Record<Driver, string> = {
  rates: 'Rates',
  inflation: 'Inflation',
  growth: 'Growth',
  commodity: 'Commodity',
  currency: 'Currency',
  trade: 'Trade',
  fiscal: 'Fiscal',
  regulation: 'Regulation',
  geopolitics: 'Geopolitics',
  weather: 'Weather',
}
export const DIRECTION: Record<Direction, string> = { up: 'Up', down: 'Down' }
export const HORIZON: Record<Horizon, string> = {
  under_6_months: 'Under 6 months',
  '6_to_18_months': '6 to 18 months',
  over_18_months: 'Over 18 months',
}
export const STAGE: Record<Stage, string> = {
  emerging: 'Emerging',
  underway: 'Underway',
  mature: 'Mature',
  fading: 'Fading',
}
export const STRENGTHS = [2, 1, 0, -1, -2] as const
export const EXPOSURES = [2, 1, -1, -2] as const
export const STRENGTH_HINT: Record<(typeof STRENGTHS)[number], string> = {
  2: 'holds strongly',
  1: 'holds',
  0: 'no view',
  '-1': 'evidence points the other way',
  '-2': 'evidence points strongly the other way',
}

export function labels(theme: ThemeDetails): string {
  return `${DRIVER[theme.driver]} · ${GEOGRAPHY[theme.geography]} · ${DIRECTION[theme.direction]}`
}

/** The day after an ISO date, as an ISO date. */
export function dayAfter(day: string): string {
  const next = new Date(`${day}T00:00:00Z`)
  next.setUTCDate(next.getUTCDate() + 1)
  return next.toISOString().slice(0, 10)
}

export function strengthOption(value: number): string {
  return `${formatScore(String(value))}, ${STRENGTH_HINT[value as (typeof STRENGTHS)[number]]}`
}

