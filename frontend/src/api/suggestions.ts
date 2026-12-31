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

/** Confirms the split or bonus an action_pending suggestion found, on the terms it stored. */
export function useConfirmAction() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) => {
      const { error, response } = await api.POST('/api/suggestions/{suggestion_id}/confirm-action', {
        params: { path: { suggestion_id: id } },
      })
      if (error || !response.ok) throw refusal(error, 'The action could not be confirmed.')
    },
    // The lots are rebuilt with the action, so holdings and realised gains are read again.
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: SUGGESTIONS }),
        queryClient.invalidateQueries({ queryKey: ['holdings'] }),
        queryClient.invalidateQueries({ queryKey: ['tax', 'realised'] }),
      ]),
  })
}

export type AlertChannels = components['schemas']['AlertChannelsOut']
type AlertChannelsChange = components['schemas']['AlertChannelsChange']
export type AlertType = components['schemas']['AlertType']

const ALERT_CHANNELS = [...SUGGESTIONS, 'alert-channels'] as const

/** Which channels each alert type goes out on besides the Alerts inbox. */
export function useAlertChannels() {
  return useQuery({
    queryKey: ALERT_CHANNELS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/suggestions/alert-channels')
      if (error || !response.ok) throw new Error('The alert channels could not be loaded.')
      return data
    },
  })
}

/** Saves only the channels named, so a page opened before another change does not undo it. */
export function useSetAlertChannels() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (row: AlertChannelsChange) => {
      const { data, error, response } = await api.PUT('/api/suggestions/alert-channels', { body: { channels: [row] } })
      if (error || !response.ok) throw refusal(error, 'The alert channels could not be saved.')
      return data
    },
    onSuccess: (data) => queryClient.setQueryData(ALERT_CHANNELS, data),
  })
}
