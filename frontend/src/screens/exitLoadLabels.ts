import type { ExitLoadUnit } from '../api/exitLoads'

export const UNIT_WORDS: Record<ExitLoadUnit, [string, string]> = { days: ['day', 'days'], months: ['month', 'months'] }

/** `365 days`, `1 month`. */
export function period(count: number, unit: ExitLoadUnit): string {
  const [one, many] = UNIT_WORDS[unit]
  return `${count} ${count === 1 ? one : many}`
}
