import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Universe = components['schemas']['UniverseOut']
export type Member = components['schemas']['MemberOut']
export type SectorSummary = components['schemas']['SectorOut']
export type ImportRecord = components['schemas']['ImportOut']
export type Imported = components['schemas']['ImportedOut']
export type SectorBasis = Member['basis']

const UNIVERSE = ['universe'] as const
const PLACEMENT = ['universe', 'placement'] as const

/** Confirm keeps a member in the sector it is in now. Move puts it in another. Both set it by hand. */
export interface Placement {
  kind: 'confirm' | 'move'
  sectorCode: string
}

export interface PlacementOutcome extends Placement {
  member: Member
}

export interface Upload {
  file: File
  /** The date the file describes, `YYYY-MM-DD`. */
  asOf: string
}

function refusal(error: unknown, fallback: string): Error {
  const detail = (error as { detail?: unknown } | null)?.detail
  return new Error(typeof detail === 'string' ? detail : fallback)
}

export function useUniverse() {
  return useQuery({
    queryKey: UNIVERSE,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/universe')
      if (error) throw new Error('The Nifty 500 could not be loaded.')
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
      const { data, error } =
        kind === 'confirm'
          ? await api.POST('/api/universe/instruments/{isin}/sector/confirm', request)
          : await api.PUT('/api/universe/instruments/{isin}/sector', request)
      if (error) throw refusal(error, 'The sector could not be saved.')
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
      const { data, error } = await api.POST('/api/universe/imports', {
        params: { query: { as_of: asOf, file_name: file.name } },
        // The schema's binary string is the file itself, sent as raw bytes so the api, not the
        // browser, decides whether it is valid UTF-8.
        body: file as unknown as string,
        bodySerializer: (body) => body,
        headers: { 'content-type': 'text/csv' },
      })
      if (error) throw refusal(error, 'The file could not be loaded.')
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: UNIVERSE }),
  })
}
