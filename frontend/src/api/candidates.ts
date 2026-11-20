import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type CandidateBoard = components['schemas']['BoardOut']
export type BoardRow = components['schemas']['BoardRowOut']
export type BoardState = components['schemas']['BoardState']
export type CandidateState = components['schemas']['CandidateState']
export type CandidateDetail = components['schemas']['CandidateDetailOut']
export type SectorReading = components['schemas']['SectorReadingOut']
export type Thesis = components['schemas']['ThesisIn']

const CANDIDATES = ['candidates'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** Screened names follow the shortlist under the settings in force, so the board is read again whenever it is shown. */
export function useCandidateBoard() {
  return useQuery({
    queryKey: [...CANDIDATES, 'board'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/candidates')
      if (error || !response.ok) throw new Error('The candidate board could not be loaded.')
      return data
    },
  })
}

export function useCandidate(isin: string | null) {
  return useQuery({
    queryKey: [...CANDIDATES, 'detail', isin ?? ''],
    enabled: isin !== null,
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/candidates/{isin}', {
        params: { path: { isin: isin ?? '' } },
      })
      if (error || !response.ok) throw refusal(error, 'The company could not be loaded.')
      return data
    },
  })
}

/** A decision moves a name on the board and on the Screen page's shortlist, so both are read again. */
function useDecision<Input>(write: (input: Input) => Promise<void>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: CANDIDATES }),
        queryClient.invalidateQueries({ queryKey: ['screen', 'runs'] }),
      ]),
  })
}

export function useStartResearch() {
  return useDecision(async ({ isin, runId }: { isin: string; runId?: number }) => {
    const { error, response } = await api.POST('/api/candidates', { body: { isin, run_id: runId ?? null } })
    if (error || !response.ok) throw refusal(error, 'Research could not be started.')
  })
}

export function useSetCandidateState() {
  return useDecision(async ({ isin, state, reason }: { isin: string; state: CandidateState; reason?: string }) => {
    const { error, response } = await api.PUT('/api/candidates/{isin}/state', {
      params: { path: { isin } },
      body: { state, reason: reason ?? null },
    })
    if (error || !response.ok) throw refusal(error, 'The decision could not be saved.')
  })
}

export function useSetThesis() {
  return useDecision(async ({ isin, thesis }: { isin: string; thesis: Thesis }) => {
    const { error, response } = await api.PUT('/api/candidates/{isin}/thesis', {
      params: { path: { isin } },
      body: thesis,
    })
    if (error || !response.ok) throw refusal(error, 'The thesis could not be saved.')
  })
}
