import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Suggestions = components['schemas']['SuggestionsOut']
export type Suggestion = components['schemas']['InboxSuggestionOut']
export type SuggestionState = components['schemas']['SuggestionState']
export type SuggestionKind = components['schemas']['SuggestionKind']

export const SUGGESTIONS = ['suggestions'] as const

export interface SuggestionFilter {
  state?: SuggestionState
  kind?: SuggestionKind
  limit?: number
}

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useSuggestions(filter: SuggestionFilter = {}) {
  return useQuery({
    queryKey: [...SUGGESTIONS, filter],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/suggestions', { params: { query: filter } })
      if (error || !response.ok) throw new Error('The suggestions could not be loaded.')
      return data
    },
  })
}

export type Move =
  | { kind: 'snooze'; id: number; until: string }
  | { kind: 'dismiss'; id: number }
  | { kind: 'act'; id: number; note: string | null }

async function send(move: Move) {
  const path = { suggestion_id: move.id }
  switch (move.kind) {
    case 'snooze':
      return api.POST('/api/suggestions/{suggestion_id}/snooze', { params: { path }, body: { until: move.until } })
    case 'dismiss':
      return api.POST('/api/suggestions/{suggestion_id}/dismiss', { params: { path } })
    case 'act':
      return api.POST('/api/suggestions/{suggestion_id}/act', { params: { path }, body: { note: move.note } })
  }
}

export function useMoveSuggestion() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (move: Move) => {
      const { error, response } = await send(move)
      if (error || !response.ok) throw refusal(error, 'The suggestion could not be changed.')
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SUGGESTIONS }),
  })
}
