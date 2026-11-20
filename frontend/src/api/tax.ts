import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type TaxRule = components['schemas']['TaxRuleOut']
export type TaxProfile = components['schemas']['TaxProfileOut']
export type TaxProfileIn = components['schemas']['TaxProfileIn']
export type SchemeTaxClass = components['schemas']['SchemeTaxClass']
export type TaxAssetClass = components['schemas']['TaxAssetClass']
export type SchemeClass = components['schemas']['SchemeClassOut']
export type SchemeClassPage = components['schemas']['SchemeClassPage']
export type SchemeOverrideIn = components['schemas']['SchemeOverrideIn']

const RULES = ['tax', 'rules'] as const
const PROFILE = ['tax', 'profile'] as const
const SCHEMES = ['tax', 'schemes'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useTaxRules() {
  return useQuery({
    queryKey: RULES,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/tax/rules')
      if (error || !response.ok) throw new Error('The tax rules could not be loaded.')
      return data
    },
  })
}

export function useTaxProfile() {
  return useQuery({
    queryKey: PROFILE,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/tax/profile')
      if (error || !response.ok) throw new Error('The tax profile could not be loaded.')
      return data
    },
  })
}

export function useSetTaxProfile() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (profile: TaxProfileIn): Promise<TaxProfile> => {
      const { data, error, response } = await api.PUT('/api/tax/profile', { body: profile })
      if (error || !response.ok) throw refusal(error, 'The tax profile could not be saved.')
      return data
    },
    onSuccess: async (profile) => {
      await queryClient.cancelQueries({ queryKey: PROFILE, exact: true })
      queryClient.setQueryData(PROFILE, profile)
    },
  })
}

export interface SchemeFilter {
  taxClass: SchemeTaxClass | null
  after: number | null
}

export function useSchemeClasses({ taxClass, after }: SchemeFilter) {
  return useQuery({
    queryKey: [...SCHEMES, taxClass, after],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/tax/schemes', {
        params: { query: { class: taxClass ?? undefined, after: after ?? undefined, limit: 50 } },
      })
      if (error || !response.ok) throw new Error('The scheme tax classes could not be loaded.')
      return data
    },
    placeholderData: keepPreviousData,
  })
}

export function useSetSchemeClass(amfiCode: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: SchemeOverrideIn): Promise<SchemeClass> => {
      const { data, error, response } = await api.PUT('/api/tax/schemes/{amfi_code}/class', {
        params: { path: { amfi_code: amfiCode } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The override could not be saved.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SCHEMES }),
  })
}

export function useClearSchemeClass(amfiCode: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<SchemeClass> => {
      const { data, error, response } = await api.DELETE('/api/tax/schemes/{amfi_code}/class', {
        params: { path: { amfi_code: amfiCode } },
      })
      if (error || !response.ok) throw refusal(error, 'The override could not be removed.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: SCHEMES }),
  })
}
