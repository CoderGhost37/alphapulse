import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

type Spend = components['schemas']['SpendOut']

const SPEND = ['extraction', 'spend'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useSpend() {
  return useQuery({
    queryKey: SPEND,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/extraction/spend')
      if (error || !response.ok) throw new Error('The OpenAI spend could not be loaded.')
      return data
    },
  })
}

export function useSetCap() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (monthlyUsd: string): Promise<Spend> => {
      const { data, error, response } = await api.PUT('/api/extraction/cap', {
        body: { monthly_usd: monthlyUsd },
      })
      if (error || !response.ok) throw refusal(error, 'The cap could not be saved.')
      return data
    },
    onSuccess: (spend) => queryClient.setQueryData(SPEND, spend),
  })
}
