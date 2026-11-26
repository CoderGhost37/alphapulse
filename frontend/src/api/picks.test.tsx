import { QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { OVERVIEW } from './overview'
import { useRebuildPlan, useSetPlaced } from './picks'
import { createQueryClient } from './queryClient'

function withClient() {
  const client = createQueryClient()
  client.setQueryData(OVERVIEW, { as_of: '2026-11-26' })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return { client, wrapper }
}

function answer(body: unknown) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })))
}

describe('a tick or a rebuild on Today', () => {
  it('marks the Overview to be read again once a tick is saved', async () => {
    const { client, wrapper } = withClient()
    answer({ status: 'ready', actions: [] })
    const { result } = renderHook(() => useSetPlaced(), { wrapper })

    await act(() => result.current.mutateAsync({ planId: 1, isin: 'INE040A01034', placed: true }))

    await waitFor(() => expect(client.getQueryState(OVERVIEW)?.isInvalidated).toBe(true))
  })

  it('marks the Overview to be read again once a plan is rebuilt', async () => {
    const { client, wrapper } = withClient()
    answer({ status: 'ready', actions: [] })
    const { result } = renderHook(() => useRebuildPlan(), { wrapper })

    await act(() => result.current.mutateAsync({ cash: '24000', planId: 1 }))

    await waitFor(() => expect(client.getQueryState(OVERVIEW)?.isInvalidated).toBe(true))
  })
})
