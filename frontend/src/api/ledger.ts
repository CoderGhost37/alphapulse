import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type AccountKind = components['schemas']['AccountKind']
export type TradeImport = components['schemas']['TradeImportOut']
export type TradeOutcome = components['schemas']['TradeOutcomeOut']

/** The api's reason, which says in words why a change was refused. */
export function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = error.detail
    if (typeof detail === 'string') return new Error(detail)
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) => (typeof item === 'object' && item !== null && 'msg' in item ? String(item.msg) : null))
        .filter((message): message is string => message !== null)
      if (messages.length > 0) return new Error(messages.join(' '))
    }
  }
  return new Error(fallback)
}

// Years of trades are well under a megabyte; the api refuses more than 2 MiB.
const MAX_TRADE_FILE_BYTES = 2 * 1024 * 1024

/** Imports Groww's stocks trade export, or with `check` only says what an import would do. */
export function useUploadTradeFile() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ file, check }: { file: File; check: boolean }): Promise<TradeImport> => {
      if (file.size > MAX_TRADE_FILE_BYTES) throw new Error("The file is larger than 2 MiB, so it is not Groww's stocks trade export.")
      const { data, error, response } = await api.POST('/api/ledger/trade-files', {
        params: { query: { check } },
        // The file itself, as raw bytes, so the api reads it as Groww wrote it.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        headers: { 'content-type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' },
      })
      if (error || !response.ok) throw refusal(error, 'The file could not be read.')
      return data
    },
    // An import can move lots, so holdings are read again with it.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['holdings'] }),
  })
}
