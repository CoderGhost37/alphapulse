import type { TrendCalmPool, TrendCalmReason } from '../api/trendcalm'
import { Change } from '../components/Change'
import { KEPT_YOUNG, trendAfter, trendBefore } from './trendCalmSentences'

/** Why a stock is among the 20: its 12-month return and its trend rank at the review, among `pool`. */
export function Reason({ reason, pool }: { reason: TrendCalmReason; pool: TrendCalmPool }) {
  const kept = reason.kept_young ? KEPT_YOUNG : null
  return (
    <>
      {trendBefore(reason)}
      {reason.r12_pct !== null ? <Change kind="percent" value={reason.r12_pct} decimals={1} /> : '–'}
      {trendAfter(reason, pool)}
      {kept}
    </>
  )
}
