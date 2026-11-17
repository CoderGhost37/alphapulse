import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { RouterProvider } from 'react-router'
import { createQueryClient } from '../api/queryClient'
import { createTestRouter } from '../router'

/** Renders the whole app at a path, with a fresh query cache so tests do not share readings. */
export function renderApp(path: string) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={createTestRouter([path])} />
    </QueryClientProvider>,
  )
}
