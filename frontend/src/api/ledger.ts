import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'
import { SUGGESTIONS } from './suggestions'

export type LedgerAccount = components['schemas']['LedgerAccountOut']
export type AccountKind = components['schemas']['AccountKind']
export type LedgerTransaction = components['schemas']['LedgerTransactionOut']
export type TransactionType = components['schemas']['TransactionType']
export type EntryFields = components['schemas']['EntryFields']
export type TransactionInput = components['schemas']['LedgerTransactionIn']
export type LedgerInstrument = components['schemas']['LedgerInstrumentOut']
export type LedgerScheme = components['schemas']['LedgerSchemeOut']
export type LedgerAction = components['schemas']['LedgerActionOut']
export type ActionInput = components['schemas']['LedgerActionIn']
export type ListedSplitBonus = components['schemas']['ListedSplitBonusOut']
export type CorporateActionType = components['schemas']['CorporateActionType']
export type ActionFile = components['schemas']['ActionFileOut']
export type ImportedActionFile = components['schemas']['ImportedFileOut']
export type ActionDispute = components['schemas']['DisputeOut']
export type TradeImport = components['schemas']['TradeImportOut']
export type TradeOutcome = components['schemas']['TradeOutcomeOut']
export type Payout = components['schemas']['PayoutOut']
export type PayoutInput = components['schemas']['PayoutIn']
export type PayoutFields = components['schemas']['PayoutFields']

// Every ledger change can move lots, so holdings are read again with it.
const LEDGER = ['ledger'] as const
const HOLDINGS = ['holdings'] as const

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

export function useAccounts() {
  return useQuery({
    queryKey: [...LEDGER, 'accounts'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/accounts')
      if (error || !response.ok) throw new Error('The accounts could not be loaded.')
      return data
    },
  })
}

export function useTransactions() {
  return useQuery({
    queryKey: [...LEDGER, 'transactions'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/transactions')
      if (error || !response.ok) throw new Error('The transactions could not be loaded.')
      return data
    },
  })
}

export function useCorporateActions() {
  return useQuery({
    queryKey: [...LEDGER, 'actions'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/corporate-actions')
      if (error || !response.ok) throw new Error('The corporate actions could not be loaded.')
      return data
    },
  })
}

export function useListedActions(isin: string | null) {
  return useQuery({
    queryKey: [...LEDGER, 'listed', isin],
    enabled: isin !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/corporate-actions/listed', {
        params: { query: { isin: isin ?? '' } },
      })
      if (error || !response.ok) throw new Error('What Upstox and the uploaded files list could not be loaded.')
      return data
    },
  })
}

// NSE's download for a few years of every equity is a few MB; the api refuses more than 8 MiB.
export const MAX_ACTION_FILE_BYTES = 8 * 1024 * 1024

export function useActionFiles() {
  return useQuery({
    queryKey: [...LEDGER, 'action-files'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/corporate-actions/files')
      if (error || !response.ok) throw new Error('The uploaded files could not be loaded.')
      return data
    },
  })
}

export function useActionDisputes() {
  return useQuery({
    queryKey: [...LEDGER, 'action-disputes'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/corporate-actions/disputes')
      if (error || !response.ok) throw new Error('The disagreements could not be loaded.')
      return data
    },
  })
}

export function useUploadActionFile() {
  return useChange(async (file: File): Promise<ImportedActionFile> => {
    if (file.size > MAX_ACTION_FILE_BYTES) throw new Error("The file is larger than 8 MiB. Choose NSE's corporate actions CSV for a shorter range.")
    const { data, error, response } = await api.POST('/api/corporate-actions/files', {
      params: { query: { file_name: file.name } },
      // The file itself, as raw bytes, so the api reads it as NSE wrote it.
      body: file as unknown as string,
      bodySerializer: (body) => body,
      headers: { 'content-type': 'text/csv' },
    })
    if (error || !response.ok) throw refusal(error, 'The file could not be loaded.')
    return data
  })
}

// Years of trades are well under a megabyte; the api refuses more than 2 MiB.
export const MAX_TRADE_FILE_BYTES = 2 * 1024 * 1024

/** Imports Groww's stocks trade export, or with `check` only says what an import would do. */
export function useUploadTradeFile() {
  return useChange(async ({ file, check }: { file: File; check: boolean }): Promise<TradeImport> => {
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
  })
}

export function useInstrumentSearch(query: string) {
  const q = query.trim()
  return useQuery({
    queryKey: [...LEDGER, 'instruments', q],
    enabled: q !== '',
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/ledger/instruments', { params: { query: { q } } })
      if (error || !response.ok) throw new Error('The instruments could not be searched.')
      return data
    },
  })
}

export function useSchemeSearch(query: string) {
  const q = query.trim()
  return useQuery({
    queryKey: [...LEDGER, 'schemes', q],
    enabled: q !== '',
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/ledger/schemes', { params: { query: { q } } })
      if (error || !response.ok) throw new Error('The schemes could not be searched.')
      return data
    },
  })
}

function useChange<Input, Output>(write: (input: Input) => Promise<Output>, keys: (readonly string[])[] = []) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: LEDGER }),
        queryClient.invalidateQueries({ queryKey: HOLDINGS }),
        ...keys.map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      ])
    },
  })
}

export function useCreateAccount() {
  return useChange(async (body: { kind: AccountKind; institution: string; number: string }) => {
    const { data, error, response } = await api.POST('/api/accounts', { body })
    if (error || !response.ok) throw refusal(error, 'The account could not be created.')
    return data
  })
}

export function useRenameAccount() {
  return useChange(async ({ id, ...body }: { id: number; institution: string; number: string }) => {
    const { data, error, response } = await api.PATCH('/api/accounts/{account_id}', {
      params: { path: { account_id: id } },
      body,
    })
    if (error || !response.ok) throw refusal(error, 'The account could not be renamed.')
    return data
  })
}

export function useAddTransaction() {
  return useChange(async (body: TransactionInput) => {
    const { data, error, response } = await api.POST('/api/transactions', { body })
    if (error || !response.ok) throw refusal(error, 'The transaction could not be added.')
    return data
  })
}

export function useEditTransaction() {
  return useChange(async ({ id, body }: { id: number; body: EntryFields }) => {
    const { data, error, response } = await api.PUT('/api/transactions/{transaction_id}', {
      params: { path: { transaction_id: id } },
      body,
    })
    if (error || !response.ok) throw refusal(error, 'The change could not be saved.')
    return data
  })
}

export function useDeleteTransaction() {
  return useChange(async (id: number) => {
    const { error, response } = await api.DELETE('/api/transactions/{transaction_id}', {
      params: { path: { transaction_id: id } },
    })
    if (error || !response.ok) throw refusal(error, 'The transaction could not be deleted.')
  })
}

export function useAddCorporateAction() {
  return useChange(async (body: ActionInput) => {
    const { data, error, response } = await api.POST('/api/corporate-actions', { body })
    if (error || !response.ok) throw refusal(error, 'The corporate action could not be added.')
    return data
  }, [SUGGESTIONS])
}

export function useDeleteCorporateAction() {
  return useChange(async (id: number) => {
    const { error, response } = await api.DELETE('/api/corporate-actions/{action_id}', {
      params: { path: { action_id: id } },
    })
    if (error || !response.ok) throw refusal(error, 'The corporate action could not be deleted.')
  })
}

export function usePayouts() {
  return useQuery({
    queryKey: [...LEDGER, 'payouts'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/payouts')
      if (error || !response.ok) throw new Error('The payouts could not be loaded.')
      return data
    },
  })
}

export function useAddPayout() {
  return useChange(async (body: PayoutInput) => {
    const { data, error, response } = await api.POST('/api/payouts', { body })
    if (error || !response.ok) throw refusal(error, 'The payout could not be added.')
    return data
  })
}

export function useEditPayout() {
  return useChange(async ({ id, body }: { id: number; body: PayoutFields }) => {
    const { data, error, response } = await api.PUT('/api/payouts/{payout_id}', {
      params: { path: { payout_id: id } },
      body,
    })
    if (error || !response.ok) throw refusal(error, 'The change could not be saved.')
    return data
  })
}

export function useDeletePayout() {
  return useChange(async (id: number) => {
    const { error, response } = await api.DELETE('/api/payouts/{payout_id}', {
      params: { path: { payout_id: id } },
    })
    if (error || !response.ok) throw refusal(error, 'The payout could not be deleted.')
  })
}
