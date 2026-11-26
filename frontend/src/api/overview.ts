import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

type Schemas = components['schemas']

export type Overview = Schemas['OverviewOut']
export type OverviewNextSteps = Schemas['OverviewNextStepsOut']
export type OverviewNextStep = Schemas['OverviewNextStepOut']
export type OverviewIndex = Schemas['OverviewIndexOut']
export type OverviewAllowance = Schemas['OverviewAllowanceOut']
export type OverviewWhere = Schemas['OverviewWhereOut']
export type OverviewSectors = Schemas['OverviewSectorsOut']
export type OverviewLargest = Schemas['OverviewLargestOut']
export type OverviewFundRule = Schemas['OverviewFundRuleOut']
export type OverviewTrendCalmRule = Schemas['OverviewTrendCalmRuleOut']
export type OverviewFreshness = Schemas['OverviewFreshnessOut']
export type OverviewFresh = Schemas['OverviewFreshOut']
export type MoneyKind = Schemas['MoneyKind']
export type OverviewUnvouched = Schemas['OverviewUnvouchedOut']

export const OVERVIEW = ['overview'] as const

/**
 * Read afresh every time the page opens, so a step ticked on Today a moment ago never shows as
 * still to do, and not when the window regains focus, since a read is costly.
 */
export function useOverview() {
  return useQuery({
    queryKey: OVERVIEW,
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
    queryFn: async (): Promise<Overview> => {
      const { data, response } = await api.GET('/api/overview')
      if (!data) throw new Error(`The overview could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}
