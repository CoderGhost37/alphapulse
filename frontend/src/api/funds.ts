import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type FundList = components['schemas']['FundListOut']
export type Fund = components['schemas']['FundOut']
export type FundCategory = components['schemas']['CategoryOut']
export type FundSort = components['schemas']['FundSort']
export type FundDetail = components['schemas']['FundDetailOut']
export type TerMonth = components['schemas']['TerMonthOut']
export type RollingHorizon = components['schemas']['RollingHorizonOut']
export type RollingWindow = components['schemas']['RollingWindowOut']
export type Rolling = components['schemas']['RollingOut']
export type SchemeTaxClass = components['schemas']['SchemeTaxClass']

const FUNDS = ['funds'] as const
export const PAGE_SIZE = 50

export interface FundFilter {
  category: string | null
  taxClass: SchemeTaxClass | null
  search: string
  sort: FundSort
  offset: number
}

export function useFunds({ category, taxClass, search, sort, offset }: FundFilter) {
  const q = search.trim().length >= 2 ? search.trim() : undefined
  return useQuery({
    queryKey: [...FUNDS, 'list', category, taxClass, q, sort, offset],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/funds', {
        params: {
          query: {
            category: category ?? undefined,
            tax_class: taxClass ?? undefined,
            q,
            sort,
            offset,
            limit: PAGE_SIZE,
          },
        },
      })
      if (error || !response.ok) throw new Error('The funds could not be loaded.')
      return data
    },
    placeholderData: keepPreviousData,
  })
}

export function useFund(code: number | null) {
  return useQuery({
    queryKey: [...FUNDS, 'one', code],
    enabled: code !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/funds/{amfi_code}', {
        params: { path: { amfi_code: code ?? 0 } },
      })
      if (response.status === 404) throw new Error(`No scheme has AMFI code ${code}.`)
      if (error || !response.ok) throw new Error('The scheme could not be loaded.')
      return data
    },
  })
}
