import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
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

export function useAuthState() {
  return useQuery({
    queryKey: AUTH_STATE,
    queryFn: async (): Promise<AuthState> => {
      const { data } = await api.GET('/api/auth/state')
      if (!data) throw new Error('The login state could not be read.')
      return data
    },
    staleTime: 0,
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
      return queryClient.fetchQuery({
        queryKey: AUTH_STATE,
        queryFn: async () => {
          const { data } = await api.GET('/api/auth/state')
          if (!data) throw new Error('The login state could not be read.')
          return data
        },
      })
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
      queryClient.removeQueries()
    },
  })
}

export const useLogout = () => useEndSessions('/api/auth/logout')
export const useLogoutEverywhere = () => useEndSessions('/api/auth/logout-everywhere')

/**
 * Whether this browser may see the portfolio. `open` when no portfolio lock is set, so a login
 * is enough. `unknown` until the api has said.
 */
export type PortfolioAccess = 'unknown' | 'open' | 'locked' | 'unlocked'

export function usePortfolioAccess(): PortfolioAccess {
  const { data, isError } = useAuthState()
  // With no reading the screens ask anyway: the api refuses what this browser may not see.
  if (!data) return isError ? 'open' : 'unknown'
  if (!data.portfolio_lock_set) return 'open'
  return data.portfolio_unlocked ? 'unlocked' : 'locked'
}

/** Whether the parts that read the portfolio should render and ask the api. */
export function showsPortfolio(access: PortfolioAccess): boolean {
  return access === 'open' || access === 'unlocked'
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
      restartLive()
      queryClient.setQueryData<AuthState>(AUTH_STATE, (state) => state && { ...state, portfolio_unlocked: false, unlocked_until: null })
      // What was read while unlocked holds the portfolio, so none of it stays in the cache.
      return queryClient.resetQueries({ predicate: (query) => query.queryKey[0] !== AUTH_STATE[0] })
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
