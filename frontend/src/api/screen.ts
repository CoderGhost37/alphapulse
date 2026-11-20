import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type UniverseScreen = components['schemas']['ScreenOut']
export type ScreenName = components['schemas']['ScreenNameOut']
export type ScreenSector = components['schemas']['ScreenSectorOut']
export type ScreenStep = components['schemas']['ScreenStepOut']
export type ScreenSettings = components['schemas']['ScreenSettingsOut']
export type Step = components['schemas']['ScreenStep']
export type ScreenSettingsIn = components['schemas']['ScreenSettingsIn']
export type Bucket = components['schemas']['Bucket']
export type Held = components['schemas']['Held']
export type ScreenGate = components['schemas']['ScreenGateOut']
export type GateCheck = components['schemas']['GateCheckOut']
export type AuditorConcern = components['schemas']['AuditorConcernOut']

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
      if (error || !response.ok) throw new Error('The screen settings could not be loaded.')
      return data
    },
  })
}

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** Every run's screen uses the settings in force, so a save reloads the screens too. */
export function useSetScreenSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (settings: ScreenSettingsIn): Promise<ScreenSettings> => {
      const { data, error, response } = await api.PUT('/api/screen/settings', { body: settings })
      if (error || !response.ok) throw refusal(error, 'The settings could not be saved.')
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

/** A concern drops its company at step 5 in every run's screen, so a change reloads the screens. */
export function useSetAuditorConcern() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ isin, reason }: { isin: string; reason: string }): Promise<AuditorConcern> => {
      const { data, error, response } = await api.PUT('/api/screen/auditor-concerns/{isin}', {
        params: { path: { isin } },
        body: { reason },
      })
      if (error || !response.ok) throw refusal(error, 'The auditor concern could not be saved.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [...SCREEN, 'runs'] }),
  })
}

export function useClearAuditorConcern() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (isin: string): Promise<void> => {
      const { error, response } = await api.DELETE('/api/screen/auditor-concerns/{isin}', {
        params: { path: { isin } },
      })
      if (error || !response.ok) throw refusal(error, 'The auditor concern could not be cleared.')
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [...SCREEN, 'runs'] }),
  })
}
