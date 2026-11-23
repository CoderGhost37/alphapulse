import { useQuery } from '@tanstack/react-query'
import Big from 'big.js'

export const FUND_OWNERSHIP_URL = 'https://amcs.fund/api/v1/stocks'

export interface FundPosition {
  holdingCrore: string
  schemeCount: number
  estimatedFlowCrore: string | null
  equityWeightPercent: string | null
  rank: number | null
}

export interface OwnershipSnapshot {
  month: string
  previousMonth: string
  positions: ReadonlyMap<string, FundPosition>
}

const INVALID = 'The amcs.fund snapshot has an unsupported format. Try the source links below.'
const DECIMAL = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/
const MONTH = /^\d{4}-(?:0[1-9]|1[0-2])$/

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) throw new Error(INVALID)
  return Object.fromEntries(Object.entries(value))
}

function month(value: unknown): string {
  if (typeof value !== 'string' || !MONTH.test(value) || value < '2000-01') throw new Error(INVALID)
  return value
}

function decimal(value: unknown): Big {
  if (typeof value !== 'string' || value.length > 100 || !DECIMAL.test(value)) throw new Error(INVALID)
  const parsed = new Big(value)
  if (Math.abs(parsed.e) > 100) throw new Error(INVALID)
  return parsed
}

/** JSON number tokens stay decimal strings before any binary floating point reaches the model. */
export function parseOwnershipSnapshot(text: string): OwnershipSnapshot {
  const parsed: unknown = JSON.parse(text, (_key: string, value: unknown, context?: { source?: string }): unknown => {
    if (typeof value !== 'number') return value
    if (!context?.source) throw new Error(INVALID)
    return context.source
  })
  const root = record(parsed)
  const data = record(root.data)
  const currentMonth = month(root.month)
  const previousMonth = month(data.prev_month)
  const expectedPrevious = new Date(`${currentMonth}-01T00:00:00Z`)
  expectedPrevious.setUTCMonth(expectedPrevious.getUTCMonth() - 1)
  if (
    root.unit !== 'INR_cr' || data.month !== currentMonth ||
    (data.unit !== undefined && data.unit !== 'INR_cr') ||
    previousMonth !== expectedPrevious.toISOString().slice(0, 7) ||
    currentMonth > new Date().toISOString().slice(0, 7) ||
    !Array.isArray(data.cols) || !Array.isArray(data.rows)
  ) throw new Error(INVALID)

  const columns = data.cols
  if (columns.some((column) => typeof column !== 'string') || new Set(columns).size !== columns.length) {
    throw new Error(INVALID)
  }
  const isinColumn = columns.indexOf('isin')
  const holdingColumn = columns.indexOf('cr')
  const schemesColumn = columns.indexOf('n_sch')
  const flowColumn = columns.indexOf('flow')
  if ([isinColumn, holdingColumn, schemesColumn, flowColumn].some((index) => index < 0)) throw new Error(INVALID)

  const positions = new Map<string, FundPosition>()
  let totalEquity = new Big(0)
  for (const row of data.rows) {
    if (!Array.isArray(row) || row.length !== columns.length) throw new Error(INVALID)
    const isin: unknown = row[isinColumn]
    if (typeof isin !== 'string' || !/^[A-Z]{2}[A-Z0-9]{9}[0-9]$/.test(isin) || positions.has(isin)) {
      throw new Error(INVALID)
    }
    const holding = decimal(row[holdingColumn])
    const schemes = decimal(row[schemesColumn])
    if (holding.lt(0) || schemes.lt(0) || !schemes.eq(schemes.round(0)) || schemes.gt(Number.MAX_SAFE_INTEGER)) {
      throw new Error(INVALID)
    }
    const flow: unknown = row[flowColumn]
    positions.set(isin, {
      holdingCrore: holding.toFixed(),
      schemeCount: Number(schemes.toFixed()),
      estimatedFlowCrore: flow === null ? null : decimal(flow).toFixed(),
      equityWeightPercent: null,
      rank: null,
    })
    totalEquity = totalEquity.plus(holding)
  }

  const ranked = [...positions.values()].filter((position) => new Big(position.holdingCrore).gt(0))
    .sort((left, right) => new Big(right.holdingCrore).cmp(left.holdingCrore))
  let rank = 0
  let previousHolding: string | null = null
  ranked.forEach((position, index) => {
    if (position.holdingCrore !== previousHolding) rank = index + 1
    previousHolding = position.holdingCrore
    position.rank = rank
  })
  for (const position of positions.values()) {
    position.equityWeightPercent = totalEquity.eq(0)
      ? null
      : new Big(position.holdingCrore).times(100).div(totalEquity).toFixed(8)
  }
  return { month: currentMonth, previousMonth, positions }
}

export function useFundOwnership() {
  return useQuery({
    queryKey: ['external', 'amcs.fund', 'stocks'],
    queryFn: async ({ signal }): Promise<OwnershipSnapshot> => {
      const response = await fetch(FUND_OWNERSHIP_URL, {
        signal: AbortSignal.any([signal, AbortSignal.timeout(15_000)]),
        credentials: 'omit',
        referrerPolicy: 'no-referrer',
      })
      if (!response.ok) throw new Error('amcs.fund is unavailable. Try again or use the source links below.')
      return parseOwnershipSnapshot(await response.text())
    },
    enabled: false,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchInterval: false,
  })
}
