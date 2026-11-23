import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type PreviewIn = components['schemas']['PreviewIn']
export type Preview = components['schemas']['PreviewOut']
export type PreviewLot = components['schemas']['PreviewLotOut']
export type Estimate = components['schemas']['TaxEstimateOut']
export type Bucket = components['schemas']['BucketOut']
export type ExemptionUsed = components['schemas']['ExemptionUsedOut']
export type Wait = components['schemas']['WaitOut']
export type LoadWait = components['schemas']['LoadWaitOut']
export type LotLoad = components['schemas']['LotLoadOut']
export type YearView = components['schemas']['YearViewOut']
export type YearTax = components['schemas']['YearTaxOut']
export type ChargeLine = components['schemas']['ChargeLineOut']
export type SetOffStep = components['schemas']['SetOffStepOut']
export type Realised = components['schemas']['RealisedOut']
export type RealisedPart = components['schemas']['RealisedPartOut']

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

/** Worked out when asked and never stored, so it runs on each submit rather than from a cache. */
export function useSellPreview() {
  return useMutation({
    mutationFn: async (body: PreviewIn): Promise<Preview> => {
      const { data, error, response } = await api.POST('/api/tax/preview', { body })
      if (error || !response.ok) throw refusal(error, 'The preview could not be worked out.')
      return data
    },
  })
}

export function useRealised(fy: number | null) {
  return useQuery({
    queryKey: ['tax', 'realised', fy],
    staleTime: 0,
    // Keeps the year picker on screen while the next year loads.
    placeholderData: keepPreviousData,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/tax/realised', {
        params: { query: fy === null ? {} : { fy } },
      })
      if (error || !response.ok) throw new Error('The realised gains could not be loaded.')
      return data
    },
  })
}

export function realisedCsvUrl(fy: number): string {
  return `/api/tax/realised.csv?fy=${fy}`
}
