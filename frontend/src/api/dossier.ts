import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Dossier = components['schemas']['DossierOut']
export type PeerView = components['schemas']['PeerViewOut']
export type PeerMetric = components['schemas']['PeerMetricOut']
export type DossierValuation = components['schemas']['DossierValuationOut']
export type ValuationMonth = components['schemas']['ValuationMonthOut']
export type Standing = components['schemas']['StandingOut']
export type RedFlag = components['schemas']['RedFlagOut']
export type FlagStatus = components['schemas']['FlagStatus']
export type DossierSettings = components['schemas']['DossierSettingsOut']

const DOSSIER = ['dossier'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** Read now from the statements, bars and settings stored, so it is read again whenever it is shown. */
export function useDossier(isin: string | null) {
  return useQuery({
    queryKey: [...DOSSIER, 'company', isin ?? ''],
    enabled: isin !== null,
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/dossier/{isin}', {
        params: { path: { isin: isin ?? '' } },
      })
      if (error || !response.ok) throw refusal(error, 'The company could not be loaded.')
      return data
    },
  })
}

export function useDossierSettings() {
  return useQuery({
    queryKey: [...DOSSIER, 'settings'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/dossier/settings')
      if (error || !response.ok) throw new Error('The reverse DCF settings could not be loaded.')
      return data
    },
  })
}

/** New rates change every company's reverse DCF, so every dossier is read again. */
export function useSetDossierSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { discount_rate: string; terminal_growth: string }) => {
      const { data, error, response } = await api.PUT('/api/dossier/settings', { body })
      if (error || !response.ok) throw refusal(error, 'The settings could not be saved.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: DOSSIER }),
  })
}
