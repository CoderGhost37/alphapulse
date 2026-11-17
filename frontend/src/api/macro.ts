import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type MacroSeries = components['schemas']['SeriesOut']
export type ObservationSeries = components['schemas']['ObservationSeries']
export type Observation = components['schemas']['ObservationOut']

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export const SOURCE_LABELS: Record<MacroSeries['source'], string> = {
  world_bank: 'World Bank',
  imf: 'IMF',
  mospi: 'MOSPI',
  amfi: 'AMFI',
  upstox: 'Upstox',
  groww: 'Groww',
  cas: 'CAS',
  manual: 'Manual',
  sip_estimate: 'SIP estimate',
  nse_indices: 'NSE Indices',
  fred: 'FRED',
}

/** A period named by its first day, shown at the series' own grain: `2025` or `Sep 2026`. */
export function formatPeriod(periodStart: string, frequency: MacroSeries['frequency']): string {
  const [year, month] = periodStart.split('-')
  return frequency === 'annual' ? year! : `${MONTHS[Number(month) - 1]} ${year}`
}

/** The end of an IST calendar day, so `as_of` includes everything stored that day. */
export function endOfIstDay(day: string): string {
  return `${day}T23:59:59+05:30`
}

export function rawContentUrl(artifactId: number): string {
  return `/api/raw-artifacts/${artifactId}/content`
}

export function useMacroSeries() {
  return useQuery({
    queryKey: ['macro', 'series'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/macro/series')
      if (error) throw new Error('The macro series could not be loaded.')
      return data
    },
  })
}

export function useObservations(seriesId: number | null, asOfDay: string | null) {
  return useQuery({
    queryKey: ['macro', 'observations', seriesId, asOfDay],
    enabled: seriesId !== null,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/macro/series/{series_id}/observations', {
        params: {
          path: { series_id: seriesId! },
          query: asOfDay ? { as_of: endOfIstDay(asOfDay) } : {},
        },
      })
      if (error) throw new Error('The observations could not be loaded.')
      return data
    },
  })
}
