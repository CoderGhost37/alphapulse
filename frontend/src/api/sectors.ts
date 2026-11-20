import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Activity = components['schemas']['ActivityOut']
export type SectorActivity = components['schemas']['SectorActivityOut']
export type ActivitySeries = components['schemas']['ActivitySeriesOut']
export type GrowthTerm = components['schemas']['GrowthTermOut']

const ACTIVITY = ['sectors', 'activity'] as const
const SERIES = [...ACTIVITY, 'series'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useActivity() {
  return useQuery({
    queryKey: ACTIVITY,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/activity')
      if (error || !response.ok) throw new Error('Activity acceleration could not be loaded.')
      return data
    },
  })
}

export function useActivitySeries() {
  return useQuery({
    queryKey: SERIES,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/activity/series')
      if (error || !response.ok) throw new Error('The activity series could not be loaded.')
      return data.series
    },
  })
}

/** The write's answer replaces the cache. A read already under way is cancelled so it cannot land after it. */
function useSaved() {
  const queryClient = useQueryClient()
  return {
    onSuccess: async (activity: Activity) => {
      await queryClient.cancelQueries({ queryKey: ACTIVITY, exact: true })
      queryClient.setQueryData(ACTIVITY, activity)
    },
    // A refusal can mean another tab changed the choice, so read it again.
    onError: () => queryClient.invalidateQueries({ queryKey: ACTIVITY, exact: true }),
  }
}

export function useSetActivitySeries() {
  const saved = useSaved()
  return useMutation({
    mutationFn: async ({
      sectorCode,
      seriesId,
      reason,
    }: {
      sectorCode: string
      seriesId: number
      reason: string
    }): Promise<Activity> => {
      const { data, error, response } = await api.PUT('/api/sectors/{sector_code}/activity-series', {
        params: { path: { sector_code: sectorCode } },
        body: { series_id: seriesId, reason },
      })
      if (error || !response.ok) throw refusal(error, 'The series could not be saved.')
      return data
    },
    ...saved,
  })
}

export function useRemoveActivitySeries() {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (sectorCode: string): Promise<Activity> => {
      const { data, error, response } = await api.DELETE('/api/sectors/{sector_code}/activity-series', {
        params: { path: { sector_code: sectorCode } },
      })
      if (error || !response.ok) throw refusal(error, 'The series could not be removed.')
      return data
    },
    ...saved,
  })
}

export type ResearchRunSummary = components['schemas']['ResearchRunSummaryOut']
export type ResearchRun = components['schemas']['ResearchRunOut']
export type ResearchRunTake = components['schemas']['ResearchRunTakeOut']
export type RunFactor = components['schemas']['RunFactorOut']
export type SectorScore = components['schemas']['SectorScoreOut']
export type TrendBase = components['schemas']['TrendBaseOut']
export type SectorStage = components['schemas']['SectorStage']
export type FactorValue = components['schemas']['FactorValueOut']
export type FactorWeights = components['schemas']['FactorWeightsOut']
export type Factor = components['schemas']['Factor']
export type Allocation = components['schemas']['AllocationOut']
export type AllocationRow = components['schemas']['AllocationRowOut']
export type AllocationSettings = components['schemas']['AllocationSettingsOut']
export type AllocationSettingsIn = components['schemas']['AllocationSettingsIn']
export type AllocationMode = components['schemas']['AllocationMode']

const RUNS = ['sectors', 'runs'] as const
const WEIGHTS = ['sectors', 'factor-weights'] as const
const ALLOCATION = ['sectors', 'allocation'] as const

function runKey(runId: number, against: number | null) {
  return [...RUNS, runId, against] as const
}

export function useResearchRuns() {
  return useQuery({
    queryKey: RUNS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/runs')
      if (error || !response.ok) throw new Error('The research runs could not be loaded.')
      return data.runs
    },
  })
}

export function useResearchRun(runId: number | null, against: number | null) {
  return useQuery({
    queryKey: runKey(runId ?? 0, against),
    enabled: runId !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/runs/{run_id}', {
        params: { path: { run_id: runId ?? 0 }, query: against === null ? {} : { against } },
      })
      if (error || !response.ok) throw new Error('The research run could not be loaded.')
      return data
    },
  })
}

export function useTakeResearchRun() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<ResearchRunTake> => {
      const { data, error, response } = await api.POST('/api/sectors/runs')
      if (error || !response.ok) throw refusal(error, 'The run could not be taken.')
      return data
    },
    onSuccess: async (taken) => {
      const { run, against } = taken.result
      queryClient.setQueryData(runKey(run.id, against?.id ?? null), taken.result)
      await queryClient.invalidateQueries({ queryKey: RUNS, exact: true })
    },
  })
}

export function useFactorWeights() {
  return useQuery({
    queryKey: WEIGHTS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/factor-weights')
      if (error || !response.ok) throw new Error('The factor weights could not be loaded.')
      return data
    },
  })
}

export function useSetFactorWeights() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (weights: Partial<Record<Factor, string>>): Promise<FactorWeights> => {
      const { data, error, response } = await api.PUT('/api/sectors/factor-weights', { body: { weights } })
      if (error || !response.ok) throw refusal(error, 'The weights could not be saved.')
      return data
    },
    onSuccess: async (weights) => {
      await queryClient.cancelQueries({ queryKey: WEIGHTS, exact: true })
      queryClient.setQueryData(WEIGHTS, weights)
    },
    onError: () => queryClient.invalidateQueries({ queryKey: WEIGHTS, exact: true }),
  })
}

export function useAllocationSettings() {
  return useQuery({
    queryKey: ALLOCATION,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/allocation')
      if (error || !response.ok) throw new Error('The sector weight settings could not be loaded.')
      return data
    },
  })
}

/** Every run shows its weights under the settings in force, so a save reloads the runs too. */
export function useSetAllocationSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (settings: AllocationSettingsIn): Promise<AllocationSettings> => {
      const { data, error, response } = await api.PUT('/api/sectors/allocation', { body: settings })
      if (error || !response.ok) throw refusal(error, 'The settings could not be saved.')
      return data
    },
    onSuccess: async (settings) => {
      await queryClient.cancelQueries({ queryKey: ALLOCATION, exact: true })
      queryClient.setQueryData(ALLOCATION, settings)
      await queryClient.invalidateQueries({ queryKey: RUNS })
    },
    onError: () => queryClient.invalidateQueries({ queryKey: ALLOCATION, exact: true }),
  })
}

export type SectorCompanies = components['schemas']['SectorCompaniesOut']
export type SetMetric = components['schemas']['SetMetricOut']
export type SectorCompany = components['schemas']['SectorCompanyOut']

/** A sector's companies, compared within it on the statements known when read. */
export function useSectorCompanies(sectorCode: string | null) {
  return useQuery({
    queryKey: ['sectors', 'companies', sectorCode ?? ''],
    enabled: sectorCode !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/{sector_code}/companies', {
        params: { path: { sector_code: sectorCode ?? '' } },
      })
      if (error || !response.ok) throw new Error('The companies could not be loaded.')
      return data
    },
  })
}

export type Backtest = components['schemas']['BacktestOut']
export type BacktestHorizon = components['schemas']['HorizonOut']
export type BacktestStats = components['schemas']['StatsOut']
export type BacktestYear = components['schemas']['YearOut']
export type BacktestMonth = components['schemas']['MonthOut']
export type BacktestWindow = components['schemas']['WindowOut']

/** The latest backtest of the sector model, null until one is taken. */
export function useSectorBacktest() {
  return useQuery({
    queryKey: ['sectors', 'backtest'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/sectors/backtest')
      if (error || !response.ok) throw new Error('The backtest could not be loaded.')
      return data.backtest
    },
  })
}
