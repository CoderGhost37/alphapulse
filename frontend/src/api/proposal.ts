import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type PortfolioProposal = components['schemas']['PortfolioProposalOut']
export type PortfolioSector = components['schemas']['PortfolioSectorOut']
export type PortfolioStock = components['schemas']['PortfolioStockOut']
export type ProposalSource = components['schemas']['ProposalSource']
export type ProposalSettings = components['schemas']['ProposalSettingsOut']
export type ProposalSettingsIn = components['schemas']['ProposalSettingsIn']
export type StockWeighting = components['schemas']['StockWeighting']
export type MixRow = components['schemas']['MixRowOut']

const PROPOSAL = ['proposal'] as const
const SETTINGS = [...PROPOSAL, 'settings'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** The proposal follows the decisions, the screen and every setting in force, so it is read again whenever it is shown. */
export function useProposal(runId: number | null, source: ProposalSource) {
  return useQuery({
    queryKey: [...PROPOSAL, 'runs', runId ?? 0, source],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/proposal', {
        params: { query: runId === null ? { source } : { run_id: runId, source } },
      })
      if (error || !response.ok) throw refusal(error, 'The proposal could not be loaded.')
      return data
    },
  })
}

export function useProposalSettings() {
  return useQuery({
    queryKey: SETTINGS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/proposal/settings')
      if (error || !response.ok) throw new Error('The proposal settings could not be loaded.')
      return data
    },
  })
}

export function useSetProposalSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (settings: ProposalSettingsIn): Promise<ProposalSettings> => {
      const { data, error, response } = await api.PUT('/api/proposal/settings', { body: settings })
      if (error || !response.ok) throw refusal(error, 'The settings could not be saved.')
      return data
    },
    onSuccess: async (settings) => {
      await queryClient.cancelQueries({ queryKey: SETTINGS, exact: true })
      queryClient.setQueryData(SETTINGS, settings)
      await queryClient.invalidateQueries({ queryKey: [...PROPOSAL, 'runs'] })
    },
    onError: () => queryClient.invalidateQueries({ queryKey: SETTINGS, exact: true }),
  })
}
