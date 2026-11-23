import { describe, expect, it } from 'vitest'
import { parseOwnershipSnapshot } from './fundOwnership'

const COLS = ['key', 'isin', 'cr', 'n_sch', 'flow']
const FIRST = 'INE090A01021'
const SECOND = 'INE040A01034'

function payload(rows: unknown[], overrides: Record<string, unknown> = {}) {
  return JSON.stringify({
    unit: 'INR_cr', month: '2025-10',
    data: { month: '2025-10', prev_month: '2025-09', cols: COLS, rows },
    ...overrides,
  })
}

describe('amcs.fund ownership snapshot', () => {
  it('matches by ISIN and computes weight and rank from exact decimal holdings', () => {
    const snapshot = parseOwnershipSnapshot(`{
      "unit":"INR_cr","month":"2025-10",
      "data":{"month":"2025-10","prev_month":"2025-09",
        "cols":["flow","n_sch","cr","isin","key"],
        "rows":[[0,2,9007199254740992.01,"${FIRST}","ICICIBANK"],
          [null,3,9007199254740992.02,"${SECOND}","HDFCBANK"]]}}
    `)
    expect(snapshot.month).toBe('2025-10')
    expect(snapshot.previousMonth).toBe('2025-09')
    expect(snapshot.positions.get(FIRST)).toEqual({
      holdingCrore: '9007199254740992.01', schemeCount: 2,
      estimatedFlowCrore: '0', equityWeightPercent: '50.00000000', rank: 2,
    })
    expect(snapshot.positions.get(SECOND)?.rank).toBe(1)
    expect(snapshot.positions.get(SECOND)?.estimatedFlowCrore).toBeNull()
    expect(snapshot.positions.get('INE002A01018')).toBeUndefined()
  })

  it('normalizes exponent tokens, preserves negative flow, and excludes exits from rank', () => {
    const snapshot = parseOwnershipSnapshot(`{
      "unit":"INR_cr","month":"2025-10",
      "data":{"month":"2025-10","prev_month":"2025-09","cols":${JSON.stringify(COLS)},
        "rows":[["A","${FIRST}",1.5e2,2,-1.2e1],["B","${SECOND}",0,0,null]]}}
    `)
    expect(snapshot.positions.get(FIRST)).toEqual({
      holdingCrore: '150', schemeCount: 2, estimatedFlowCrore: '-12',
      equityWeightPercent: '100.00000000', rank: 1,
    })
    expect(snapshot.positions.get(SECOND)?.rank).toBeNull()
    expect(snapshot.positions.get(SECOND)?.equityWeightPercent).toBe('0.00000000')
  })

  it('gives equal holdings equal rank and does not invent a weight for a zero total', () => {
    const tied = parseOwnershipSnapshot(payload([
      ['A', FIRST, '10', 2, 0], ['B', SECOND, '10.0', 1, null],
    ]))
    expect([...tied.positions.values()].map((position) => position.rank)).toEqual([1, 1])
    const zero = parseOwnershipSnapshot(payload([['A', FIRST, 0, 0, 0]]))
    expect(zero.positions.get(FIRST)?.equityWeightPercent).toBeNull()
  })

  it.each([
    ['duplicate ISINs', [['A', FIRST, 10, 2, 0], ['B', FIRST, 20, 3, 0]]],
    ['missing cells', [['A', FIRST, 10, 2]]],
    ['negative holdings', [['A', FIRST, -1, 2, 0]]],
    ['fractional scheme count', [['A', FIRST, 10, 1.5, 0]]],
    ['unsafe scheme count', [['A', FIRST, 10, '9007199254740992', 0]]],
    ['malformed decimals', [['A', FIRST, '12 crore', 2, 0]]],
    ['missing flow', [['A', FIRST, 10, 2, '']]],
    ['invalid ISIN', [['A', 'ICICIBANK', 10, 2, 0]]],
  ])('rejects %s instead of reporting misleading ownership', (_name, rows) => {
    expect(() => parseOwnershipSnapshot(payload(rows))).toThrow()
  })

  it.each([
    { unit: 'INR' },
    { month: '2025-13' },
    { month: '9999-01' },
    { data: { month: '2025-09', prev_month: '2025-08', cols: COLS, rows: [] } },
    { data: { month: '2025-10', prev_month: '2025-08', cols: COLS, rows: [] } },
    { data: { month: '2025-10', prev_month: '2025-09', cols: ['isin', 'cr', 'flow'], rows: [] } },
    { data: { month: '2025-10', prev_month: '2025-09', cols: [...COLS, 'cr'], rows: [] } },
    { data: null },
  ])('rejects unsupported schema or inconsistent dates %#', (overrides) => {
    expect(() => parseOwnershipSnapshot(payload([], overrides))).toThrow()
  })

  it('rejects non-JSON without trying to display partial data', () => {
    expect(() => parseOwnershipSnapshot('<html>unavailable</html>')).toThrow()
  })
})
