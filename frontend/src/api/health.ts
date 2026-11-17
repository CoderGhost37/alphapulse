import { useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Health = components['schemas']['Health']

export interface HealthReading {
  health: Health
  /** 200 when healthy. 503 when the api is up but a dependency failed. */
  httpStatus: 200 | 503
}

/** The api did not give a health reading at all: the network failed or something else answered. */
export class ApiUnreachableError extends Error {
  override name = 'ApiUnreachableError'
}

function isHealth(value: unknown): value is Health {
  if (typeof value !== 'object' || value === null) return false
  const { status, database } = value as Record<string, unknown>
  return (status === 'ok' || status === 'degraded') && (database === 'ok' || database === 'error')
}

export async function fetchHealth(): Promise<HealthReading> {
  const result = await api.GET('/healthz').catch((cause: unknown) => {
    throw new ApiUnreachableError('The browser could not reach the API.', { cause })
  })
  if (result.data) return { health: result.data, httpStatus: 200 }
  // The schema lists only 200, but the api answers 503 with the same body when the database
  // check fails, and that is a reading, not an outage.
  if (result.response.status === 503 && isHealth(result.error)) {
    return { health: result.error, httpStatus: 503 }
  }
  throw new ApiUnreachableError(`The API did not answer with a health reading (HTTP ${result.response.status}).`)
}

export const HEALTH_REFRESH_MS = 15_000

export function useHealth() {
  return useQuery({
    queryKey: ['healthz'],
    queryFn: fetchHealth,
    refetchInterval: HEALTH_REFRESH_MS,
  })
}
