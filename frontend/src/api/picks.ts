import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { OVERVIEW } from './overview'
import type { components } from './schema'

type Schemas = components['schemas']

export type PicksToday = Schemas['PicksTodayOut']
export type PickAction = PicksToday['actions'][number]
export type ActionKind = PickAction['action']
export type Sizing = Schemas['PicksBuyOut']['sizing']
export type PickPrice = Schemas['PicksPriceOut']
export type PickSector = Schemas['PicksSectorOut']
export type PickNews = Schemas['PicksNewsOut']
export type PicksMonth = Schemas['PicksMonthOut']
export type PicksPortfolio = Schemas['PicksPortfolioOut']
export type PicksCounts = Schemas['PicksCountsOut']
export type PicksPlan = Schemas['PicksPlanOut']
export type PickStep = Schemas['PicksStepOut']
export type PlanWaiting = Schemas['PlanWaiting']
export type PlanRebuildRefused = Schemas['PicksRebuildRefusedOut']
export type PicksTracking = Schemas['PicksTrackingOut']
export type FundPicks = Schemas['FundPicksOut']
export type FundPick = Schemas['PicksPickOut']
export type PicksMover = Schemas['PicksMoverOut']

const TODAY = ['picks', 'today'] as const

export function usePicksToday() {
  return useQuery({
    queryKey: TODAY,
    queryFn: async (): Promise<PicksToday> => {
      const { data, response } = await api.GET('/api/picks/today')
      if (!data || !response.ok) throw new Error(`Today’s suggestions could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}

/** The plan changed under the screen: the tick was for a plan that is no longer current. */
export class PlanChangedError extends Error {}

export interface PlacedTick {
  planId: number
  isin: string
  placed: boolean
}

/** `today` with one step's tick set or cleared, and the progress count moved to match. Unchanged when `today` shows another plan. */
export function withPlaced(today: PicksToday, planId: number, isin: string, placedAt: string | null): PicksToday {
  const target = today.actions.find((action) => action.isin === isin)
  const step = target?.step
  if (today.plan?.id !== planId || !step || (step.placed_at === null) === (placedAt === null)) return today
  // Groww already counts a step it shows done, so the tick moves nothing then.
  const moved = step.groww_done ? 0 : placedAt === null ? -1 : 1
  return {
    ...today,
    plan: { ...today.plan, steps_done: today.plan.steps_done + moved },
    actions: today.actions.map((action) => (action.isin === isin && action.step ? { ...action, step: { ...action.step, placed_at: placedAt } } : action)),
  }
}

const PLACED = ['picks', 'placed'] as const

/** The steps whose tick is still being saved, by ISIN, with the value being saved. */
export function usePendingTicks(): ReadonlyMap<string, boolean> {
  const ticks = useMutationState({
    filters: { mutationKey: PLACED, status: 'pending' },
    select: (mutation) => mutation.state.variables as PlacedTick | undefined,
  })
  return new Map(ticks.flatMap((tick) => (tick === undefined ? [] : [[tick.isin, tick.placed] as const])))
}

/**
 * Ticks a plan step as placed in Groww, or clears the tick. A note for him that is sent nowhere.
 * The tick shows at once and is taken back if the api refuses it. Each tick reads Today again
 * once it settles, so the last read of the server wins: answers can arrive out of order, and an
 * earlier one lacks the ticks saved after it.
 */
export function useSetPlaced() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: PLACED,
    mutationFn: async ({ planId, isin, placed }: PlacedTick): Promise<PicksToday> => {
      const { data, error, response } = await api.PUT('/api/picks/plan/{plan_id}/lines/{isin}/placed', {
        params: { path: { plan_id: planId, isin } },
        body: { placed },
      })
      if (response.status === 409) {
        throw new PlanChangedError('The plan changed since this page loaded, so the tick was not saved. The page now shows the current plan.')
      }
      if (!data || !response.ok) {
        const detail = typeof error?.detail === 'string' ? ` ${error.detail}` : ''
        throw new Error(`The tick could not be saved (HTTP ${response.status}).${detail}`)
      }
      return data
    },
    onMutate: async ({ planId, isin, placed }) => {
      await queryClient.cancelQueries({ queryKey: TODAY })
      const before = queryClient.getQueryData<PicksToday>(TODAY)
      const previous = before?.actions.find((action) => action.isin === isin)?.step?.placed_at ?? null
      queryClient.setQueryData<PicksToday>(TODAY, (current) => current && withPlaced(current, planId, isin, placed ? (previous ?? new Date().toISOString()) : null))
      return { previous }
    },
    onError: (error, { planId, isin }, context) => {
      if (error instanceof PlanChangedError) return
      queryClient.setQueryData<PicksToday>(TODAY, (current) => current && withPlaced(current, planId, isin, context?.previous ?? null))
    },
    onSuccess: () => queryClient.removeQueries({ queryKey: OVERVIEW }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: TODAY }),
  })
}

/** The api built no plan: the body says why. */
export class PlanRebuildRefusedError extends Error {
  readonly refusal: PlanRebuildRefused

  constructor(refusal: PlanRebuildRefused) {
    super(refusal.detail)
    this.refusal = refusal
  }
}

/** The api would not take the amount. */
export class CashRefusedError extends Error {}

export interface PlanRebuild {
  /** Rupees as a decimal string, with no commas. */
  cash: string
  /** The plan he confirmed the rebuild over, or null when Today showed none. */
  planId: number | null
}

/**
 * Builds a new plan from today's Groww holdings and the money he states is waiting in Groww.
 * Today then shows the new plan. When the plan changed under him, Today is read again.
 */
export function useRebuildPlan() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ cash, planId }: PlanRebuild): Promise<PicksToday> => {
      const { data, error, response } = await api.POST('/api/picks/plan/rebuild', { body: { cash, plan_id: planId } })
      if (data) return data
      if (response.status === 409 && error && 'reason' in error) throw new PlanRebuildRefusedError(error)
      if (response.status === 422) throw new CashRefusedError()
      throw new Error(`The plan could not be rebuilt (HTTP ${response.status}).`)
    },
    onSuccess: async (today) => {
      // A read of Today sent before the rebuild could land after it and put the old plan back.
      await queryClient.cancelQueries({ queryKey: TODAY })
      queryClient.setQueryData(TODAY, today)
      queryClient.removeQueries({ queryKey: OVERVIEW })
    },
    onError: (error) => {
      if (error instanceof PlanRebuildRefusedError && error.refusal.reason === 'plan_changed') void queryClient.invalidateQueries({ queryKey: TODAY })
    },
  })
}

/** A stored month's list, or `missing` when no usable month is stored yet. */
export type FundPicksReading = { kind: 'list'; picks: FundPicks } | { kind: 'missing'; detail: string }

export function useFundPicks(month: string | null) {
  return useQuery({
    queryKey: ['picks', 'list', month],
    queryFn: async (): Promise<FundPicksReading> => {
      const { data, error, response } = await api.GET('/api/picks', { params: { query: month ? { month } : {} } })
      if (data) return { kind: 'list', picks: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No month of fund holdings is stored yet.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The fund list could not be loaded (HTTP ${response.status}).`)
    },
  })
}

export type FundConviction = Schemas['FundConvictionOut']
export type ConvictionRow = Schemas['ConvictionRowOut']
export type ConvictionMonth = Schemas['ConvictionMonthOut']
export type ConvictionStock = Schemas['ConvictionStockOut']
export type ConvictionScheme = Schemas['ConvictionSchemeOut']

/** A stored month of scheme changes, or `missing` when none is stored for the month. */
export type FundConvictionReading = { kind: 'list'; conviction: FundConviction } | { kind: 'missing'; detail: string }

export function useFundConviction(month: string) {
  return useQuery({
    queryKey: ['picks', 'conviction', month],
    queryFn: async (): Promise<FundConvictionReading> => {
      const { data, error, response } = await api.GET('/api/picks/conviction', { params: { query: { month } } })
      if (data) return { kind: 'list', conviction: data }
      if (response.status === 404) {
        const detail = typeof error?.detail === 'string' ? error.detail : 'No fund scheme changes are stored for the month.'
        return { kind: 'missing', detail }
      }
      throw new Error(`The bought more list could not be loaded (HTTP ${response.status}).`)
    },
  })
}

export function useConvictionStock(isin: string, month: string) {
  return useQuery({
    queryKey: ['picks', 'conviction', month, isin],
    queryFn: async (): Promise<ConvictionStock> => {
      const { data, response } = await api.GET('/api/picks/conviction/{isin}', { params: { path: { isin }, query: { month } } })
      if (!data || !response.ok) throw new Error(`The schemes could not be loaded (HTTP ${response.status}).`)
      return data
    },
  })
}
