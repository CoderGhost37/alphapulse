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

/** Whether the unlock in a login state has run out by this device's clock. One with no end could never be ended here, so it counts as run out. */
function expired({ portfolio_lock_set, portfolio_unlocked, unlocked_until }: AuthState): boolean {
  return portfolio_lock_set && portfolio_unlocked && !(Date.parse(unlocked_until ?? '') > Date.now())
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
      tellOtherTabs('logout')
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

/**
 * Marks the portfolio locked on this browser, which unmounts every screen and part that shows it, and
 * then asks the api. The new read also replaces one already on its way, which may say unlocked.
 */
function markLocked(queryClient: QueryClient) {
  queryClient.setQueryData<AuthState>(AUTH_STATE, (state) => ({
    password_set: true,
    authenticated: true,
    ...state,
    portfolio_lock_set: true,
    portfolio_unlocked: false,
    unlocked_until: null,
  }))
  void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
}

/**
 * What to do once the api says this browser may not see the portfolio, by a live snapshot or a 423,
 * or the unlock's own end has passed. It hides first and then asks the api, so a failed read of the
 * login state cannot leave the portfolio on the page.
 */
export function hidePortfolio(queryClient: QueryClient) {
  const state = queryClient.getQueryData<AuthState>(AUTH_STATE)
  if (state?.portfolio_lock_set && !state.portfolio_unlocked) return
  markLocked(queryClient)
}

/** Hides the portfolio once its unlock has run out, whether or not the api can be reached. */
export function hideIfExpired(queryClient: QueryClient) {
  const state = queryClient.getQueryData<AuthState>(AUTH_STATE)
  if (state && expired(state)) hidePortfolio(queryClient)
}

/** Drops everything read while the portfolio showed, since any of it may hold the portfolio, and reads what is still on screen again. */
export function dropPortfolioReads(queryClient: QueryClient) {
  void queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== AUTH_STATE[0] })
}

const LOCKED_KEY = 'alphapulse.portfolioLockedAt'

/** The browser tells every other tab of a storage write, and not this one. */
function tellOtherTabs(what: 'locked' | 'logout') {
  try {
    localStorage.setItem(LOCKED_KEY, `${what} ${Date.now()}`)
  } catch {
    // With browser storage blocked, another tab learns of the lock at its next read.
  }
}

/** Hides the portfolio as soon as another tab of this browser locks it, and goes to log in as soon as one logs out, offline too. */
export function useOtherTabsLock() {
  const queryClient = useQueryClient()
  useEffect(() => {
    const heard = (event: StorageEvent) => {
      if (event.key !== LOCKED_KEY) return
      if (event.newValue?.startsWith('logout')) {
        // The shell leaves for the login screen on this, with or without a portfolio lock.
        queryClient.setQueryData<AuthState>(AUTH_STATE, (state) => state && { ...state, authenticated: false, portfolio_unlocked: false, unlocked_until: null })
        queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== AUTH_STATE[0] })
        void queryClient.invalidateQueries({ queryKey: AUTH_STATE })
      } else hidePortfolio(queryClient)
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
      tellOtherTabs('locked')
      restartLive()
      markLocked(queryClient)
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
