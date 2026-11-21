import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type MacroSeries = components['schemas']['SeriesOut']
export type ObservationSeries = components['schemas']['ObservationSeries']
export type Observation = components['schemas']['ObservationOut']
export type SeriesEdition = components['schemas']['SeriesEditionOut']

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
  sebi: 'SEBI',
  rbi: 'RBI',
  pib: 'PIB',
  nse_file: 'NSE file',
}

/**
 * A period named by its first day, at the series' own grain. Calendar years give `2025`,
 * `Q1 2026` and `Sep 2026`. A year that starts after January is named by both calendar years it
 * spans, so April years give `FY 2025-26` and `Q4 FY 2025-26`. A month is a month either way.
 */
export function formatPeriod(
  periodStart: string,
  series: Pick<MacroSeries, 'frequency' | 'year_start_month'>,
): string {
  const year = Number(periodStart.slice(0, 4))
  const month = Number(periodStart.slice(5, 7))
  const start = series.year_start_month
  switch (series.frequency) {
    case 'monthly':
      return `${MONTHS[month - 1]} ${year}`
    case 'quarterly': {
      const quarter = Math.floor(((month - start + 12) % 12) / 3) + 1
      return start === 1 ? `Q${quarter} ${year}` : `Q${quarter} ${spannedYear(year, month, start)}`
    }
    case 'annual':
      return start === 1 ? String(year) : spannedYear(year, month, start)
    default: {
      const unknown: never = series.frequency
      return unknown
    }
  }
}

/** The year a month falls in when years start in month `start`, such as `FY 2025-26`. */
function spannedYear(year: number, month: number, start: number): string {
  const first = month >= start ? year : year - 1
  return `FY ${first}-${String((first + 1) % 100).padStart(2, '0')}`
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
