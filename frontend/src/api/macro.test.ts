import { describe, expect, it } from 'vitest'
import { formatPeriod } from './macro'

type Naming = Parameters<typeof formatPeriod>[1]

const starting =
  (year_start_month: number) =>
  (frequency: Naming['frequency']): Naming => ({ frequency, year_start_month })
const calendar = starting(1)
const april = starting(4)

describe('formatPeriod', () => {
  it('names calendar years, quarters and months by the calendar', () => {
    expect(formatPeriod('2025-01-01', calendar('annual'))).toBe('2025')
    expect(formatPeriod('2026-09-01', calendar('monthly'))).toBe('Sep 2026')
    expect(formatPeriod('2026-01-01', calendar('quarterly'))).toBe('Q1 2026')
    expect(formatPeriod('2026-04-01', calendar('quarterly'))).toBe('Q2 2026')
    expect(formatPeriod('2026-10-01', calendar('quarterly'))).toBe('Q4 2026')
  })

  it('names each quarter of an April year within its financial year', () => {
    expect(formatPeriod('2025-04-01', april('quarterly'))).toBe('Q1 FY 2025-26')
    expect(formatPeriod('2025-07-01', april('quarterly'))).toBe('Q2 FY 2025-26')
    expect(formatPeriod('2025-10-01', april('quarterly'))).toBe('Q3 FY 2025-26')
    expect(formatPeriod('2026-01-01', april('quarterly'))).toBe('Q4 FY 2025-26')
    expect(formatPeriod('2026-04-01', april('quarterly'))).toBe('Q1 FY 2026-27')
  })

  it('names an April year by both calendar years, across a century too', () => {
    expect(formatPeriod('2025-04-01', april('annual'))).toBe('FY 2025-26')
    expect(formatPeriod('1999-04-01', april('annual'))).toBe('FY 1999-00')
    expect(formatPeriod('2100-01-01', april('quarterly'))).toBe('Q4 FY 2099-00')
    expect(formatPeriod('2009-07-01', april('quarterly'))).toBe('Q2 FY 2009-10')
  })

  it('names a month the same whatever month the year starts in', () => {
    expect(formatPeriod('2026-02-01', april('monthly'))).toBe('Feb 2026')
  })

  it('counts quarters from any other start month', () => {
    const july = starting(7)
    expect(formatPeriod('2025-07-01', july('quarterly'))).toBe('Q1 FY 2025-26')
    expect(formatPeriod('2026-04-01', july('quarterly'))).toBe('Q4 FY 2025-26')
    expect(formatPeriod('2025-07-01', july('annual'))).toBe('FY 2025-26')
  })
})
