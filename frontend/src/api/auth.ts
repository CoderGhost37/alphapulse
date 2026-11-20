import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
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
