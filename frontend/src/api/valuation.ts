import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { refusal } from './ledger'
import type { components } from './schema'

export type Valuation = components['schemas']['ValuationOut']
export type ValuationFigure = components['schemas']['ValuationFigureOut']
export type ValuationWindow = components['schemas']['ValuationWindowOut']
export type ValuationUpload = components['schemas']['ValuationUploadOut']
export type ValuationUploaded = components['schemas']['ValuationUploadedOut']

const VALUATION = ['market', 'valuation'] as const
export const MAX_FILE_BYTES = 1024 * 1024

export const WINDOW_LABELS: Record<string, string> = {
  all: 'Whole stored history',
  '10y': '10 years',
  '5y': '5 years',
}

/** Read from the stored days when asked, so it is read again whenever shown. */
export function useValuation() {
  return useQuery({
    queryKey: VALUATION,
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/market/valuation')
      if (error || !response.ok) throw new Error('The Nifty 50 P/E could not be loaded.')
      return data
    },
  })
}

/** Uploads one file. The card sends several one after another, so each reports on its own. */
export function useUploadValuations() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (file: File) => {
      if (file.size > MAX_FILE_BYTES) throw new Error(`${file.name} is larger than 1 MiB. Choose one year's CSV.`)
      const { data, error, response } = await api.POST('/api/market/valuation/uploads', {
        params: { query: { file_name: file.name } },
        // The schema's binary string is the file itself, sent as raw bytes so the api, not the
        // browser, decides how to read it.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        headers: { 'content-type': 'text/csv' },
      })
      if (error || !response.ok) throw refusal(error, `${file.name} could not be loaded.`)
      return data
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: VALUATION }),
  })
}
