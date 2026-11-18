import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Theme = components['schemas']['ThemeOut']
export type ThemeDetail = components['schemas']['ThemeDetailOut']
export type ThemeDetails = components['schemas']['ThemeDetailsIn']
export type ThemeCreate = components['schemas']['ThemeCreateIn']
export type Review = components['schemas']['ReviewIn']
export type QuoteCitation = components['schemas']['QuoteIn']
export type Evidence = components['schemas']['EvidenceOut']
export type EvidenceAdded = components['schemas']['EvidenceAddedOut']
export type ThemeStatus = Theme['status']
export type Exposure = components['schemas']['ExposureOut']
export type ExposureChange = components['schemas']['ExposureIn']
export type Tailwind = components['schemas']['TailwindOut']
export type SectorTailwind = components['schemas']['SectorTailwindOut']

const THEMES = ['themes'] as const
const LIST = [...THEMES, 'list'] as const
const TAILWIND = [...THEMES, 'tailwind'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error && typeof error.detail === 'string') {
    return new Error(error.detail)
  }
  return new Error(fallback)
}

export function useThemes() {
  return useQuery({
    queryKey: LIST,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/themes')
      if (error || !response.ok) throw new Error('The themes could not be loaded.')
      return data
    },
  })
}

export function useTheme(themeId: number | null) {
  return useQuery({
    queryKey: [...THEMES, themeId],
    enabled: themeId !== null,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/themes/{theme_id}', {
        params: { path: { theme_id: themeId ?? 0 } },
      })
      if (error || !response.ok) throw refusal(error, `Theme ${themeId} could not be loaded.`)
      return data
    },
  })
}

/** Macro tailwind per sector, from active themes' counted strengths and exposures. */
export function useTailwind() {
  return useQuery({
    queryKey: TAILWIND,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/themes/tailwind')
      if (error || !response.ok) throw new Error('The tailwind could not be loaded.')
      return data
    },
  })
}

/** Keeps the open theme, the list and the tailwind in step with what a change returned. */
function useSaved() {
  const queryClient = useQueryClient()
  return (detail: ThemeDetail) => {
    queryClient.setQueryData([...THEMES, detail.theme.id], detail)
    return Promise.all([
      queryClient.invalidateQueries({ queryKey: LIST }),
      queryClient.invalidateQueries({ queryKey: TAILWIND }),
    ])
  }
}

export function useCreateTheme() {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (body: ThemeCreate): Promise<ThemeDetail> => {
      const { data, error, response } = await api.POST('/api/themes', { body })
      if (error || !response.ok) throw refusal(error, 'The theme could not be saved.')
      return data
    },
    onSuccess: saved,
  })
}

export function useCorrectTheme(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (body: ThemeDetails): Promise<ThemeDetail> => {
      const { data, error, response } = await api.PUT('/api/themes/{theme_id}/details', {
        params: { path: { theme_id: themeId } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The details could not be saved.')
      return data
    },
    onSuccess: saved,
  })
}

export function useReviewTheme(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (body: Review): Promise<ThemeDetail> => {
      const { data, error, response } = await api.POST('/api/themes/{theme_id}/review', {
        params: { path: { theme_id: themeId } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The review could not be saved.')
      return data
    },
    onSuccess: saved,
  })
}

export function useSetThemeStatus(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (status: ThemeStatus): Promise<ThemeDetail> => {
      const { data, error, response } = await api.PUT('/api/themes/{theme_id}/status', {
        params: { path: { theme_id: themeId } },
        body: { status },
      })
      if (error || !response.ok) throw refusal(error, 'The status could not be changed.')
      return data
    },
    onSuccess: saved,
  })
}

export function useAddEvidence(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (body: QuoteCitation): Promise<EvidenceAdded> => {
      const { data, error, response } = await api.POST('/api/themes/{theme_id}/evidence', {
        params: { path: { theme_id: themeId } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The quote could not be added.')
      return data
    },
    onSuccess: (added) => saved(added.detail),
  })
}

export function useRemoveEvidence(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (evidenceId: number): Promise<ThemeDetail> => {
      const { data, error, response } = await api.DELETE('/api/themes/{theme_id}/evidence/{evidence_id}', {
        params: { path: { theme_id: themeId, evidence_id: evidenceId } },
      })
      if (error || !response.ok) throw refusal(error, 'The quote could not be removed.')
      return data
    },
    onSuccess: saved,
  })
}

export function useSetExposure(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async ({ sectorCode, ...body }: ExposureChange & { sectorCode: string }): Promise<ThemeDetail> => {
      const { data, error, response } = await api.PUT('/api/themes/{theme_id}/exposures/{sector_code}', {
        params: { path: { theme_id: themeId, sector_code: sectorCode } },
        body,
      })
      if (error || !response.ok) throw refusal(error, 'The exposure could not be saved.')
      return data
    },
    onSuccess: saved,
  })
}

export function useRemoveExposure(themeId: number) {
  const saved = useSaved()
  return useMutation({
    mutationFn: async (sectorCode: string): Promise<ThemeDetail> => {
      const { data, error, response } = await api.DELETE('/api/themes/{theme_id}/exposures/{sector_code}', {
        params: { path: { theme_id: themeId, sector_code: sectorCode } },
      })
      if (error || !response.ok) throw refusal(error, 'The exposure could not be removed.')
      return data
    },
    onSuccess: saved,
  })
}
