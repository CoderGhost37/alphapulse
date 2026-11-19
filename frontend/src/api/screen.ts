import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type UniverseScreen = components['schemas']['ScreenOut']
export type ScreenName = components['schemas']['ScreenNameOut']
export type ScreenSector = components['schemas']['ScreenSectorOut']
export type ScreenStep = components['schemas']['ScreenStepOut']
export type ScreenSettings = components['schemas']['ScreenSettingsOut']
export type Step = components['schemas']['ScreenStep']
export type Bucket = components['schemas']['Bucket']
export type Held = components['schemas']['Held']

const SCREEN = ['screen'] as const
const SETTINGS = [...SCREEN, 'settings'] as const

/**
 * The screen is computed under the allocation and screen settings in force when read, and the
 * allocation can change on the Sectors screen, so it is read again whenever it is shown.
 */
export function useUniverseScreen(runId: number | null) {
  return useQuery({
    queryKey: [...SCREEN, 'runs', runId ?? 0],
    enabled: runId !== null,
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/screen/runs/{run_id}', {
        params: { path: { run_id: runId ?? 0 } },
      })
      if (error || !response.ok) throw new Error('The screen could not be loaded.')
      return data
    },
  })
}

export function useScreenSettings() {
  return useQuery({
    queryKey: SETTINGS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/screen/settings')
      if (error || !response.ok) throw new Error('The liquidity floors could not be loaded.')
      return data
    },
  })
}

function refusal(error: unknown): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error('The floors could not be saved.')
}

/** Every run's screen uses the floors in force, so a save reloads the screens too. */
export function useSetScreenSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (settings: ScreenSettings): Promise<ScreenSettings> => {
      const { data, error, response } = await api.PUT('/api/screen/settings', { body: settings })
      if (error || !response.ok) throw refusal(error)
      return data
    },
    onSuccess: async (settings) => {
      await queryClient.cancelQueries({ queryKey: SETTINGS, exact: true })
      queryClient.setQueryData(SETTINGS, settings)
      await queryClient.invalidateQueries({ queryKey: [...SCREEN, 'runs'] })
    },
    onError: () => queryClient.invalidateQueries({ queryKey: SETTINGS, exact: true }),
  })
}
