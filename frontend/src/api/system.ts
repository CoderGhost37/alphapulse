import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Job = components['schemas']['JobOut']
export type JobRun = components['schemas']['JobRunOut']
export type RunStatus = components['schemas']['JobStatus']
export type CalendarStatus = components['schemas']['CalendarStatus']
export type MarketDay = components['schemas']['MarketDayOut']
export type RawArtifact = components['schemas']['RawArtifactOut']
export type Source = components['schemas']['Source']
export type AuditEntry = components['schemas']['AuditEntryOut']
export type Connection = components['schemas']['ConnectionOut']
export type ConnectionState = components['schemas']['ConnectionState']
export type Feed = components['schemas']['FeedOut']
export type FeedHealth = components['schemas']['FeedHealth']
export type SegmentStatus = components['schemas']['SegmentStatus']

const JOBS = ['jobs'] as const
const PAGE = 20
// While a run waits for the worker or is running, its status is polled until it ends.
const LIVE_POLL_MS = 5000
const IDLE_POLL_MS = 60_000

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

function before(pageParam: number | null) {
  return pageParam === null ? {} : { before: pageParam }
}

export function isLive(status: RunStatus): boolean {
  return status === 'pending' || status === 'running'
}

export function useJobs() {
  return useQuery({
    queryKey: JOBS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/jobs')
      if (error || !response.ok) throw new Error('The jobs could not be loaded.')
      return data
    },
    refetchInterval: (query) =>
      query.state.data?.some((job) => job.pending_run_id !== null || job.last_run?.status === 'running')
        ? LIVE_POLL_MS
        : IDLE_POLL_MS,
  })
}

/** A job's runs, newest first, a page at a time. */
export function useJobRuns(name: string | null) {
  return useInfiniteQuery({
    queryKey: [...JOBS, name, 'runs'],
    enabled: name !== null,
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET('/api/jobs/{name}/runs', {
        params: { path: { name: name ?? '' }, query: { limit: PAGE, ...before(pageParam) } },
      })
      if (error || !response.ok) throw refusal(error, 'The run history could not be loaded.')
      return data
    },
    getNextPageParam: (last) => last.next_before,
    refetchInterval: (query) =>
      query.state.data?.pages[0]?.runs.some((run) => isLive(run.status)) ? LIVE_POLL_MS : false,
  })
}

/** Asks the worker to run a job now. A request already waiting comes back instead of a second one. */
export function useRequestRun(name: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<JobRun> => {
      const { data, error, response } = await api.POST('/api/jobs/{name}/runs', {
        params: { path: { name } },
      })
      if (error || !response.ok) throw refusal(error, 'The run could not be requested.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: JOBS }),
  })
}

/** Read again every five minutes, so a page left open overnight learns the new day's session. */
export function useCalendar() {
  return useQuery({
    queryKey: ['calendar'],
    refetchInterval: 5 * 60_000,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/calendar')
      if (error || !response.ok) throw new Error('The market calendar could not be loaded.')
      return data
    },
  })
}

/** Stored files and responses, newest first, a page at a time. */
export function useRawArtifacts(source: Source | null) {
  return useInfiniteQuery({
    queryKey: ['raw-artifacts', source],
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET('/api/raw-artifacts', {
        params: { query: { limit: PAGE, ...(source === null ? {} : { source }), ...before(pageParam) } },
      })
      if (error || !response.ok) throw new Error('The raw data could not be loaded.')
      return data
    },
    getNextPageParam: (last) => last.next_before,
  })
}

/** A stored file as text, with known secret shapes redacted by the API. Stored content never changes. */
export function useRawText(artifactId: number | null) {
  return useQuery({
    queryKey: ['raw-artifacts', 'text', artifactId],
    enabled: artifactId !== null,
    staleTime: Infinity,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/raw-artifacts/{artifact_id}/content', {
        params: { path: { artifact_id: artifactId ?? 0 } },
        parseAs: 'text',
      })
      if (error || !response.ok) throw refusal(error, 'The file could not be loaded.')
      return data
    },
  })
}

/** The audit log, newest first, a page at a time. */
export function useAuditLog(entityType: string | null) {
  return useInfiniteQuery({
    queryKey: ['audit-log', entityType],
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET('/api/audit-log', {
        params: {
          query: { limit: PAGE, ...(entityType === null ? {} : { entity_type: entityType }), ...before(pageParam) },
        },
      })
      if (error || !response.ok) throw new Error('The audit log could not be loaded.')
      return data
    },
    getNextPageParam: (last) => last.next_before,
  })
}

/** Each broker connection's latest check. Polled quickly while `live`, such as while a check runs. */
export function useConnections(live: boolean) {
  return useQuery({
    queryKey: ['connections'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/connections')
      if (error || !response.ok) throw new Error('The connections could not be loaded.')
      return data.connections
    },
    refetchInterval: live ? LIVE_POLL_MS : IDLE_POLL_MS,
  })
}

/** The live feed's state. The feed rewrites it every 5 s, so it is read as often. */
export function useFeed() {
  return useQuery({
    queryKey: ['feed'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/feed')
      if (error || !response.ok) throw new Error('The feed status could not be loaded.')
      return data
    },
    refetchInterval: LIVE_POLL_MS,
  })
}
