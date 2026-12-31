import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { RouterProvider } from 'react-router'
import { AUTH_STATE, type AuthState } from '../api/auth'
import { createQueryClient } from '../api/queryClient'
import { createTestRouter } from '../router'

const NO_LOCK: AuthState = { password_set: true, authenticated: true, portfolio_lock_set: false, portfolio_unlocked: false, unlocked_until: null }

/**
 * Renders the whole app at a path, with a fresh query cache so tests do not share readings.
 * The router is returned so a test can read the address the screen moved to, and the query
 * client so it can read what the cache keeps.
 *
 * The app opens as if the login state was read once and no portfolio lock is set, so a screen's
 * test need not answer for it. A test of the lock itself passes `readAuth: true`: nothing is
 * known then until its own `/api/auth/state` answers.
 */
export function renderApp(path: string, { readAuth = false }: { readAuth?: boolean } = {}) {
  const router = createTestRouter([path])
  const queryClient = createQueryClient()
  if (!readAuth) queryClient.setQueryData(AUTH_STATE, NO_LOCK)
  const rendered = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { ...rendered, router, queryClient }
}
