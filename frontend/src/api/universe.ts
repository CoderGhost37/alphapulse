import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Universe = components['schemas']['UniverseOut']
export type Member = components['schemas']['UniverseMemberOut']
/** A member as a sector confirmation or move returns it, without its market-cap category. */
export type PlacedMember = components['schemas']['MemberOut']
export type SectorSummary = components['schemas']['SectorOut']
export type ImportRecord = components['schemas']['ImportOut']
export type Imported = components['schemas']['ImportedOut']
export type SectorBasis = Member['basis']
export type MemberCap = Member['cap']
export type CapCategory = components['schemas']['CapCategory']
export type CapList = components['schemas']['CapListOut']
export type CapImport = components['schemas']['CapImportOut']

const UNIVERSE = ['universe'] as const
const PLACEMENT = ['universe', 'placement'] as const
const CAP_LISTS = ['universe', 'cap-lists'] as const
const MAX_FILE_BYTES = 1024 * 1024
const MAX_CAP_FILE_BYTES = 4 * 1024 * 1024
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
/** The captures the AMFI card lists, newest first. */
export const CAP_LIST_LIMIT = 20

/** Confirm keeps a member in the sector it is in now. Move puts it in another. Both set it by hand. */
export interface Placement {
  kind: 'confirm' | 'move'
  sectorCode: string
}

export interface PlacementOutcome extends Placement {
  member: PlacedMember
}

export interface Upload {
  file: File
  /** The date the file describes, `YYYY-MM-DD`. */
  asOf: string
}

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useUniverse() {
  return useQuery({
    queryKey: UNIVERSE,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/universe')
      if (error || !response.ok) throw new Error('The Nifty 500 could not be loaded.')
      return data
    },
  })
}

export function usePlacement(isin: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: PLACEMENT,
    mutationFn: async ({ kind, sectorCode }: Placement): Promise<PlacementOutcome> => {
      const request = { params: { path: { isin } }, body: { sector_code: sectorCode } }
      const { data, error, response } =
        kind === 'confirm'
          ? await api.POST('/api/universe/instruments/{isin}/sector/confirm', request)
          : await api.PUT('/api/universe/instruments/{isin}/sector', request)
      if (error || !response.ok) throw refusal(error, 'The sector could not be saved.')
      return { kind, sectorCode, member: data }
    },
    // A refused confirmation means the placement moved, so the screen reloads either way.
    onSettled: () => queryClient.invalidateQueries({ queryKey: UNIVERSE }),
  })
}

/** The last placement saved, which outlives its row when a filter hides that row. */
export function useLatestPlacement(): PlacementOutcome | undefined {
  return useMutationState({
    filters: { mutationKey: PLACEMENT, status: 'success' },
    select: (mutation) => mutation.state.data as PlacementOutcome,
  }).at(-1)
}

export function useUploadConstituents() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ file, asOf }: Upload) => {
      if (file.size > MAX_FILE_BYTES) throw new Error('The file is larger than 1 MiB. Choose a smaller CSV.')
      const { data, error, response } = await api.POST('/api/universe/imports', {
        params: { query: { as_of: asOf, file_name: file.name } },
        // The schema's binary string is the file itself, sent as raw bytes so the api, not the
        // browser, decides whether it is valid UTF-8.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        headers: { 'content-type': 'text/csv' },
      })
      if (error || !response.ok) throw refusal(error, 'The file could not be loaded.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: UNIVERSE }),
  })
}

/** The latest AMFI lists captured, newest first. */
export function useCapLists() {
  return useQuery({
    queryKey: CAP_LISTS,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/universe/cap-lists', {
        params: { query: { limit: CAP_LIST_LIMIT } },
      })
      if (error || !response.ok) throw new Error('The AMFI lists could not be loaded.')
      return data
    },
  })
}

export function useUploadCapList() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (file: File): Promise<CapImport> => {
      if (file.size > MAX_CAP_FILE_BYTES) {
        throw new Error("The file is larger than 4 MiB. Choose AMFI's market-cap XLSX.")
      }
      const { data, error, response } = await api.POST('/api/universe/cap-lists', {
        params: { query: { file_name: file.name } },
        // The file itself, as raw bytes, so the api reads the workbook as AMFI wrote it.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        // Set here because a browser can leave File.type empty for an .xlsx file.
        headers: { 'content-type': XLSX },
      })
      if (error || !response.ok) throw refusal(error, 'The file could not be loaded.')
      return data
    },
    // The universe key covers the cap lists too, so both reload.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: UNIVERSE }),
  })
}
