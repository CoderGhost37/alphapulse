import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Journal = components['schemas']['JournalOut']
export type JournalEntry = components['schemas']['EntryOut']
export type JournalHorizon = components['schemas']['JournalHorizonOut']
export type JournalSummary = components['schemas']['JournalSummaryOut']
export type JournalDecision = components['schemas']['Decision']
export type JournalBucket = components['schemas']['JournalBucket']
export type RunsForward = components['schemas']['RunsForwardOut']
export type RunOutcome = components['schemas']['RunOutcomeOut']
export type RunWindow = components['schemas']['RunWindowOut']
export type RunSummary = components['schemas']['RunSummaryOut']

/** Returns are read from the closes stored when asked, so the journal is read again whenever it is shown. */
export function useJournal() {
  return useQuery({
    queryKey: ['journal', 'entries'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/journal')
      if (error || !response.ok) throw new Error('The journal could not be loaded.')
      return data
    },
  })
}

export function useRunsForward() {
  return useQuery({
    queryKey: ['journal', 'runs'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/journal/runs')
      if (error || !response.ok) throw new Error('The research runs could not be judged.')
      return data
    },
  })
}
