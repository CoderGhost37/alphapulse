import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { refusal } from './ledger'
import type { components } from './schema'

export type ExitLoad = components['schemas']['ExitLoadOut']
export type ExitLoadSchedule = components['schemas']['ScheduleOut']
export type ExitLoadInput = components['schemas']['ScheduleIn']
export type ExitLoadUnit = components['schemas']['ExitLoadUnit']

const EXIT_LOADS = ['exit-loads'] as const

export function useExitLoads() {
  return useQuery({
    queryKey: [...EXIT_LOADS, 'all'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/exit-loads')
      if (error || !response.ok) throw new Error('The exit loads could not be loaded.')
      return data
    },
  })
}

export function useExitLoad(code: number | null) {
  return useQuery({
    queryKey: [...EXIT_LOADS, code],
    enabled: code !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/exit-loads/{amfi_code}', {
        params: { path: { amfi_code: code ?? 0 } },
      })
      if (error || !response.ok) throw new Error('The exit load could not be loaded.')
      return data
    },
  })
}

function useChange<Input, Output>(write: (input: Input) => Promise<Output>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: EXIT_LOADS })
    },
  })
}

export function useSetExitLoad() {
  return useChange(async ({ code, body }: { code: number; body: ExitLoadInput }) => {
    const { data, error, response } = await api.PUT('/api/exit-loads/{amfi_code}', {
      params: { path: { amfi_code: code } },
      body,
    })
    if (error || !response.ok) throw refusal(error, 'The exit load could not be saved.')
    return data
  })
}

export function useClearExitLoad() {
  return useChange(async (code: number) => {
    const { error, response } = await api.DELETE('/api/exit-loads/{amfi_code}', {
      params: { path: { amfi_code: code } },
    })
    if (error || !response.ok) throw refusal(error, 'The exit load could not be cleared.')
  })
}
