import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api } from './client'
import { restartLive } from './live'
import type { components } from './schema'

export type AuthState = components['schemas']['AuthStateOut']

export const AUTH_STATE = ['auth', 'state'] as const

function detail(error: unknown): string | null {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return error.detail
  }
  return null
}

/** Whether the unlock in a login state has run out by this device's clock. */
function expired({ unlocked_until }: AuthState): boolean {
  return unlocked_until !== null && Date.parse(unlocked_until) <= Date.now()
}

/** The login state. An unlock already past its end reads as locked, so an answer that was slow or a clock that differs from the api's cannot open the portfolio again. */
async function readAuthState(): Promise<AuthState> {
  const { data } = await api.GET('/api/auth/state')
  if (!data) throw new Error('The login state could not be read.')
  return expired(data) ? { ...data, portfolio_unlocked: false, unlocked_until: null } : data
}

/** The login state, read again every `pollMs` when given. */
export function useAuthState(pollMs?: number) {
  return useQuery({
    queryKey: AUTH_STATE,
    queryFn: readAuthState,
    staleTime: 0,
    refetchInterval: pollMs ?? false,
  })
}

/** A login the api refused, with the api's own words: wrong password, locked out, or no password set. */
export class LoginRefusedError extends Error {
  override name = 'LoginRefusedError'
}

export function useLogin() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (password: string): Promise<AuthState> => {
      const { error, response } = await api.POST('/api/auth/login', { body: { password } }).catch(() => {
        throw new LoginRefusedError('The API could not be reached. Try again.')
      })
      if (response.status !== 204) {
        throw new LoginRefusedError(detail(error) ?? `The login failed (HTTP ${response.status}).`)
      }
      queryClient.removeQueries()
      return queryClient.fetchQuery({ queryKey: AUTH_STATE, queryFn: readAuthState })
    },
  })
}

function useEndSessions(path: '/api/auth/logout' | '/api/auth/logout-everywhere') {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const { response } = await api.POST(path)
      if (response.status !== 204) throw new Error(`The api answered HTTP ${response.status}.`)
    },
    onSuccess: () => {
      tellOtherTabs()
      queryClient.removeQueries()
    },
  })
}

export const useLogout = () => useEndSessions('/api/auth/logout')
export const useLogoutEverywhere = () => useEndSessions('/api/auth/logout-everywhere')

/**
 * Whether this browser may see the portfolio. `open` when no portfolio lock is set, so a login
 * is enough. `unknown` until the api has said, `unread` when it could not be asked.
 */
export type PortfolioAccess = 'unknown' | 'unread' | 'open' | 'locked' | 'unlocked'

/**
 * An unlock past its own deadline, which this browser knows without asking, so it holds offline
 * too. One with no deadline could never be ended here, so it counts as past.
 */
function expired(state: AuthState): boolean {
  return state.unlocked_until === null || !(Date.parse(state.unlocked_until) > Date.now())
}

export function usePortfolioAccess(): PortfolioAccess {
  const { data, isError } = useAuthState()
  // With no reading there is no deadline to hold this browser to, so nothing private shows.
  if (!data) return isError ? 'unread' : 'unknown'
  if (!data.portfolio_lock_set) return 'open'
  return data.portfolio_unlocked && !expired(data) ? 'unlocked' : 'locked'
}

/** Whether the parts that read the portfolio should render and ask the api. */
export function showsPortfolio(access: PortfolioAccess): boolean {
  return access === 'open' || access === 'unlocked'
}

/** Locks this tab's screens and drops what was read while unlocked, so no holding stays in the cache. */
function lockHere(queryClient: QueryClient) {
  queryClient.setQueryData<AuthState>(AUTH_STATE, (state) => state && { ...state, portfolio_unlocked: false, unlocked_until: null })
  return queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== AUTH_STATE[0] })
}

/**
 * What to do when the api refuses a portfolio read as locked, whatever this browser last heard: it
 * hides and forgets first and then asks, so a failed read of the login state leaves nothing on
 * the page.
 */
export function hidePortfolio(queryClient: QueryClient) {
  const state = queryClient.getQueryData<AuthState>(AUTH_STATE)
  if (state?.portfolio_lock_set && !state.portfolio_unlocked) return
  if (state) {
    queryClient.setQueryData<AuthState>(AUTH_STATE, { ...state, portfolio_lock_set: true })
    void lockHere(queryClient)
  }
  void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
}

const LOCKED_KEY = 'alphapulse.portfolioLockedAt'

/** The browser tells every other tab of a storage write, and not this one. */
function tellOtherTabs() {
  try {
    localStorage.setItem(LOCKED_KEY, String(Date.now()))
  } catch {
    // With browser storage blocked, another tab learns of the lock at its next read.
  }
}

/** How often the deadline is looked at. A single long timer would stop while the computer sleeps. */
const DEADLINE_CHECK_MS = 15_000

/** Locks this tab when its unlock runs out, online or not, and when another tab locks or logs out. */
export function usePortfolioLockWatch() {
  const queryClient = useQueryClient()
  const { data } = useAuthState()
  const until = data?.portfolio_lock_set && data.portfolio_unlocked ? data.unlocked_until : null

  useEffect(() => {
    if (until === null) return
    let timer: ReturnType<typeof setTimeout> | undefined
    const look = () => {
      clearTimeout(timer)
      const left = Date.parse(until) - Date.now()
      if (left <= 0) void lockHere(queryClient)
      else timer = setTimeout(look, Math.min(left, DEADLINE_CHECK_MS))
    }
    look()
    document.addEventListener('visibilitychange', look)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', look)
    }
  }, [queryClient, until])

  useEffect(() => {
    const heard = (event: StorageEvent) => {
      if (event.key !== LOCKED_KEY) return
      void lockHere(queryClient)
      void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
    }
    window.addEventListener('storage', heard)
    return () => window.removeEventListener('storage', heard)
  }, [queryClient])
}

export function useUnlockPortfolio() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (password: string) => {
      const { error, response } = await api.POST('/api/auth/portfolio/unlock', { body: { password } }).catch(() => {
        throw new Error('The API could not be reached. Try again.')
      })
      if (response.status !== 204) throw new Error(detail(error) ?? `The unlock failed (HTTP ${response.status}).`)
    },
    // What was read while locked left the holdings out, so all of it is read again.
    onSuccess: () => {
      restartLive()
      return queryClient.invalidateQueries()
    },
  })
}

export function useLockPortfolio() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const { response } = await api.POST('/api/auth/portfolio/lock')
      if (response.status !== 204) throw new Error(`The api answered HTTP ${response.status}.`)
    },
    onSuccess: () => {
      tellOtherTabs()
      return lockHere(queryClient)
    },
  })
}

/**
 * Where to go after logging in: a path inside the app, never another site. `//host` and
 * `/\host` read as other hosts to a browser, so only a single leading slash is accepted.
 */
export function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) return '/'
  if (raw === '/login' || raw.startsWith('/login?')) return '/'
  return raw
}

export function loginPath(next: string): string {
  return next === '/' ? '/login' : `/login?next=${encodeURIComponent(next)}`
}
