import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Consensus = components['schemas']['ConsensusOut']
export type Report = components['schemas']['ReportOut']
export type ReportEstimate = components['schemas']['EstimateOut']
export type ReportCitation = components['schemas']['CitationOut']
export type ReportRating = components['schemas']['ReportRating']
export type EstimateMetric = components['schemas']['EstimateMetric']
export type ReportInput = components['schemas']['ReportIn']
export type CitationInput = components['schemas']['CitationIn']

const REPORTS = ['reports'] as const

/** The API's reason, or for a request FastAPI refused field by field, where and why. */
function refusal(error: unknown, fallback: string): Error {
  if (typeof error !== 'object' || error === null || !('detail' in error)) return new Error(fallback)
  const { detail } = error
  if (typeof detail === 'string') return new Error(detail)
  if (Array.isArray(detail) && detail.length > 0) {
    const reasons = detail.map((item: { loc?: unknown[]; msg?: string }) => {
      const where = (item.loc ?? []).slice(1).join(' ')
      return where ? `${where}: ${item.msg ?? 'invalid'}` : (item.msg ?? 'invalid')
    })
    return new Error(`${fallback} ${reasons.join('; ')}.`)
  }
  return new Error(fallback)
}

/** Staleness and upside move with the calendar and the latest close, so the consensus is read again whenever it is shown. */
export function useReports(isin: string) {
  return useQuery({
    queryKey: [...REPORTS, isin],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/companies/{isin}/reports', {
        params: { path: { isin } },
      })
      if (error || !response.ok) throw refusal(error, 'The research reports could not be loaded.')
      return data
    },
  })
}

function useReportWrite<Input>(isin: string, write: (input: Input) => Promise<void>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: [...REPORTS, isin] }),
  })
}

export function useAddReport(isin: string) {
  return useReportWrite(isin, async ({ documentId, report }: { documentId: number; report: ReportInput }) => {
    const { error, response } = await api.POST('/api/companies/{isin}/reports', {
      params: { path: { isin } },
      body: { ...report, document_id: documentId },
    })
    if (error || !response.ok) throw refusal(error, 'The report could not be saved.')
  })
}

export function useEditReport(isin: string) {
  return useReportWrite(isin, async ({ documentId, report }: { documentId: number; report: ReportInput }) => {
    const { error, response } = await api.PUT('/api/companies/{isin}/reports/{document_id}', {
      params: { path: { isin, document_id: documentId } },
      body: report,
    })
    if (error || !response.ok) throw refusal(error, 'The report could not be saved.')
  })
}

export function useDeleteReport(isin: string) {
  return useReportWrite(isin, async (documentId: number) => {
    const { error, response } = await api.DELETE('/api/companies/{isin}/reports/{document_id}', {
      params: { path: { isin, document_id: documentId } },
    })
    if (error || !response.ok) throw refusal(error, 'The report could not be deleted.')
  })
}

/** Stored documents whose title or publisher contains `search`, newest upload first. */
export function useDocumentSearch(search: string) {
  const text = search.trim()
  return useQuery({
    queryKey: ['documents', 'search', text],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/documents', {
        params: { query: { limit: 20, ...(text ? { search: text } : {}) } },
      })
      if (error || !response.ok) throw new Error('The library could not be searched.')
      return data.documents
    },
  })
}
