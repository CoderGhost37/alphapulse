import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { SourceDocument } from './documents'
import type { components } from './schema'

export type ExtractionRun = components['schemas']['RunOut']
export type Spend = components['schemas']['SpendOut']
export type Proposal = components['schemas']['ProposalOut']
export type ProposalStatus = Proposal['status']
export type Accept = components['schemas']['AcceptIn']
export type Decision = components['schemas']['DecisionOut']

const EXTRACTION = ['extraction'] as const
const SPEND = [...EXTRACTION, 'spend'] as const
const PROPOSALS = [...EXTRACTION, 'proposals'] as const
// A queued or sending run ends within a minute or two, so its status is polled until then.
const LIVE_POLL_MS = 3000

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

function runsKey(documentId: number) {
  return [...EXTRACTION, 'runs', documentId] as const
}

export function isLive(run: ExtractionRun): boolean {
  return run.status === 'queued' || run.status === 'sending'
}

export function useExtractionRuns(documentId: number) {
  const queryClient = useQueryClient()
  return useQuery({
    queryKey: runsKey(documentId),
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/documents/{document_id}/extractions', {
        params: { path: { document_id: documentId } },
      })
      if (error || !response.ok) throw refusal(error, 'The extraction runs could not be loaded.')
      const previous = queryClient.getQueryData<ExtractionRun[]>(runsKey(documentId))
      const ended = data.runs.some((run) => !isLive(run) && previous?.some((was) => was.id === run.id && isLive(was)))
      if (ended) {
        void queryClient.invalidateQueries({ queryKey: SPEND })
        void queryClient.invalidateQueries({ queryKey: PROPOSALS })
      }
      return data.runs
    },
    refetchInterval: (query) => (query.state.data?.some(isLive) ? LIVE_POLL_MS : false),
  })
}

export function useSetSending(documentId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (maySend: boolean): Promise<SourceDocument> => {
      const { data, error, response } = await api.PUT('/api/documents/{document_id}/sending', {
        params: { path: { document_id: documentId } },
        body: { may_send: maySend },
      })
      if (error || !response.ok) throw refusal(error, 'The mark could not be saved.')
      return data
    },
    onSuccess: (document) => {
      queryClient.setQueryData(['documents', document.id], document)
      return queryClient.invalidateQueries({ queryKey: ['documents', 'list'] })
    },
  })
}

export function useRequestExtraction(documentId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const { data, error, response } = await api.POST('/api/documents/{document_id}/extractions', {
        params: { path: { document_id: documentId } },
      })
      if (error || !response.ok) throw refusal(error, 'The document could not be queued.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: runsKey(documentId) }),
  })
}

export function useSpend() {
  return useQuery({
    queryKey: SPEND,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/extraction/spend')
      if (error || !response.ok) throw new Error('The OpenAI spend could not be loaded.')
      return data
    },
  })
}

export function useSetCap() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (monthlyUsd: string): Promise<Spend> => {
      const { data, error, response } = await api.PUT('/api/extraction/cap', {
        body: { monthly_usd: monthlyUsd },
      })
      if (error || !response.ok) throw refusal(error, 'The cap could not be saved.')
      return data
    },
    onSuccess: (spend) => queryClient.setQueryData(SPEND, spend),
  })
}

export function useProposals(status: ProposalStatus) {
  return useQuery({
    queryKey: [...PROPOSALS, status],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/extraction/proposals', {
        params: { query: { status } },
      })
      if (error || !response.ok) throw new Error('The proposals could not be loaded.')
      return data.proposals
    },
  })
}

/** After a decision the queue, the themes and every run's counts may have changed. */
function useDecided() {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: PROPOSALS }),
      queryClient.invalidateQueries({ queryKey: [...EXTRACTION, 'runs'] }),
      queryClient.invalidateQueries({ queryKey: ['themes'] }),
    ])
}

export function useAcceptProposal(proposalId: number) {
  const decided = useDecided()
  return useMutation({
    mutationFn: async (body: Accept): Promise<Decision> => {
      const { data, error, response } = await api.POST('/api/extraction/proposals/{proposal_id}/accept', {
        params: { path: { proposal_id: proposalId } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The proposal could not be accepted.')
      return data
    },
    onSuccess: decided,
  })
}

export function useAddProposalToTheme(proposalId: number) {
  const decided = useDecided()
  return useMutation({
    mutationFn: async (themeId: number): Promise<Decision> => {
      const { data, error, response } = await api.POST('/api/extraction/proposals/{proposal_id}/add-to-theme', {
        params: { path: { proposal_id: proposalId } },
        body: { theme_id: themeId },
      })
      if (error || !response.ok) throw refusal(error, 'The quotes could not be added.')
      return data
    },
    onSuccess: decided,
  })
}

export function useRejectProposal(proposalId: number) {
  const decided = useDecided()
  return useMutation({
    mutationFn: async (): Promise<Decision> => {
      const { data, error, response } = await api.POST('/api/extraction/proposals/{proposal_id}/reject', {
        params: { path: { proposal_id: proposalId } },
      })
      if (error || !response.ok) throw refusal(error, 'The proposal could not be rejected.')
      return data
    },
    onSuccess: decided,
  })
}
