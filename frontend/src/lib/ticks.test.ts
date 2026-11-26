// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { niceTicks } from './ticks'

describe('niceTicks', () => {
  it('covers the data with clean steps of 1, 2 or 5 times a power of ten', () => {
    expect(niceTicks(6.5, 9.19)).toEqual([6, 7, 8, 9, 10])
    expect(niceTicks(109, 125.6)).toEqual([105, 110, 115, 120, 125, 130])
    expect(niceTicks(-1.2, 3.4)).toEqual([-2, 0, 2, 4])
  })

  it('widens a flat series so it still has a range', () => {
    const ticks = niceTicks(5, 5)
    expect(ticks[0]).toBeLessThan(5)
    expect(ticks[ticks.length - 1]).toBeGreaterThan(5)
  })
})
