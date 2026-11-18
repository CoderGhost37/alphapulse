import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type SourceDocument = components['schemas']['DocumentOut']
export type Added = components['schemas']['AddedOut']
export type PageText = components['schemas']['DocumentPageOut']
export type DocumentDetails = components['schemas']['DocumentDetails']
export type QuoteCheck = components['schemas']['QuoteCheckOut']
export type QuoteResult = QuoteCheck['result']
export type QuoteExcerpt = components['schemas']['QuoteExcerptOut']

/** The page a quote is checked against, and the exact text sent. */
export interface QuoteRequest {
  documentId: number
  parseId: number
  number: number
  quote: string
}

/** The API's limit, checked here so a file too large is never sent. */
export const MAX_PDF_BYTES = 16 * 1024 * 1024
const PDF = 'application/pdf'
const DOCUMENTS = ['documents'] as const
const LIST = [...DOCUMENTS, 'list'] as const
const LIST_LIMIT = 50

export interface Upload {
  file: File
  details: DocumentDetails
}

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function documentFileUrl(documentId: number): string {
  return `/api/documents/${documentId}/file`
}

/** The library, newest upload first, a page of documents at a time. */
export function useDocuments() {
  return useInfiniteQuery({
    queryKey: LIST,
    initialPageParam: null as number | null,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET('/api/documents', {
        params: { query: { limit: LIST_LIMIT, ...(pageParam === null ? {} : { before: pageParam }) } },
      })
      if (error || !response.ok) throw new Error('The library could not be loaded.')
      return data
    },
    getNextPageParam: (last) => last.next_before,
  })
}

export function useDocument(documentId: number | null) {
  return useQuery({
    queryKey: [...DOCUMENTS, documentId],
    enabled: documentId !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/documents/{document_id}', {
        params: { path: { document_id: documentId ?? 0 } },
      })
      if (error || !response.ok) throw refusal(error, `Document ${documentId} could not be loaded.`)
      return data
    },
  })
}

/** One physical page as a parse read it. A parse never changes, so its pages never go stale. */
export function usePageText(parseId: number | null, number: number | null) {
  return useQuery({
    queryKey: ['document-page', parseId, number],
    enabled: parseId !== null && number !== null,
    staleTime: Infinity,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/document-parses/{parse_id}/pages/{number}', {
        params: { path: { parse_id: parseId ?? 0, number: number ?? 0 } },
      })
      if (error || !response.ok) throw refusal(error, `PDF page ${number} could not be loaded.`)
      return data
    },
  })
}

/**
 * Checks a quote against one stored page each time it is called. The quote travels only in the
 * request body. No answer is cached, and a check is a mutation, so nothing resends it unasked.
 */
export function useQuoteCheck() {
  return useMutation({
    gcTime: 0,
    mutationFn: async ({ documentId, parseId, number, quote }: QuoteRequest): Promise<QuoteCheck> => {
      const { data, error, response } = await api.POST('/api/document-parses/{parse_id}/pages/{number}/quote-check', {
        params: { path: { parse_id: parseId, number } },
        body: { quote },
      })
      if (error || !response.ok) throw refusal(error, 'The quote could not be checked.')
      if (data.document_id !== documentId || data.parse_id !== parseId || data.number !== number) {
        throw new Error('The answer was for another page, so it is not shown.')
      }
      return data
    },
  })
}

export function useAddDocument() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ file, details }: Upload): Promise<Added> => {
      if (file.size > MAX_PDF_BYTES) {
        throw new Error('The file is larger than 16 MiB, the most the library takes.')
      }
      const { published_on: publishedOn, ...text } = details
      const { data, error, response } = await api.POST('/api/documents', {
        params: { query: { file_name: file.name, ...text, ...(publishedOn ? { published_on: publishedOn } : {}) } },
        // The file itself, as raw bytes, so the api reads the PDF as it was saved.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        // Set here because a browser can leave File.type empty.
        headers: { 'content-type': PDF },
      })
      if (error || !response.ok) throw refusal(error, 'The PDF could not be added.')
      return data
    },
    onSuccess: (added) => {
      queryClient.setQueryData([...DOCUMENTS, added.document.id], added.document)
      return queryClient.invalidateQueries({ queryKey: LIST })
    },
  })
}

export function useCorrectDetails(documentId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (details: DocumentDetails): Promise<SourceDocument> => {
      const { data, error, response } = await api.PUT('/api/documents/{document_id}/details', {
        params: { path: { document_id: documentId } },
        body: details,
      })
      if (error || !response.ok) throw refusal(error, 'The details could not be saved.')
      return data
    },
    onSuccess: (document) => {
      queryClient.setQueryData([...DOCUMENTS, document.id], document)
      return queryClient.invalidateQueries({ queryKey: LIST })
    },
  })
}
