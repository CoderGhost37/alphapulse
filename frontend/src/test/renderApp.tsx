import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { RouterProvider } from 'react-router'
import { createQueryClient } from '../api/queryClient'
import { createTestRouter } from '../router'

/**
 * Renders the whole app at a path, with a fresh query cache so tests do not share readings.
 * The router is returned so a test can read the address the screen moved to, and the query
 * client so it can read what the cache keeps.
 */
export function renderApp(path: string) {
  const router = createTestRouter([path])
  const queryClient = createQueryClient()
  const rendered = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return { ...rendered, router, queryClient }
}
