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
