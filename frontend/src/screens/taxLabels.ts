import type { SchemeTaxClass, TaxAssetClass } from '../api/tax'

export const ASSET_CLASS_LABELS: Record<TaxAssetClass, string> = {
  listed_equity_share: 'Listed equity shares',
  equity_oriented_fund: 'Equity-oriented funds',
  specified_debt_fund: 'Specified debt funds',
  other_fund_listed: 'Other funds, listed units',
  other_fund_unlisted: 'Other funds, unlisted units',
  gold_silver_etf: 'Gold and silver ETFs',
}

export const SCHEME_CLASS_LABELS: Record<SchemeTaxClass, string> = {
  equity_oriented_fund: 'Equity-oriented fund',
  specified_debt_fund: 'Specified debt fund',
  other_fund_listed: 'Other fund, listed units',
  other_fund_unlisted: 'Other fund, unlisted units',
  gold_silver_etf: 'Gold or silver ETF',
  needs_review: 'Needs review',
}

export const SCHEME_CLASSES = [
  'equity_oriented_fund',
  'specified_debt_fund',
  'other_fund_listed',
  'other_fund_unlisted',
  'gold_silver_etf',
  'needs_review',
] as const satisfies readonly SchemeTaxClass[]

export const OVERRIDE_CLASSES = SCHEME_CLASSES.filter(
  (value): value is Exclude<SchemeTaxClass, 'needs_review'> => value !== 'needs_review',
)

/** The day before an ISO calendar date, for showing an exclusive end as the last day included. */
export function dayBefore(day: string): string {
  const moment = new Date(`${day}T00:00:00Z`)
  moment.setUTCDate(moment.getUTCDate() - 1)
  return moment.toISOString().slice(0, 10)
}

/** `FY 2026-27` for the financial year starting in 2026. */
export function financialYear(start: number): string {
  return `FY ${start}-${String((start + 1) % 100).padStart(2, '0')}`
}
