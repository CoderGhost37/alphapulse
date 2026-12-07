import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import { refusal } from './ledger'
import type { components } from './schema'

export type Shortlists = components['schemas']['MfShortlistsOut']
export type ShortlistBucket = components['schemas']['MfBucketOut']
export type ShortlistRole = components['schemas']['MfRoleOut']
export type ListedFund = components['schemas']['MfListedOut']
export type LeftOut = components['schemas']['MfLeftOutOut']
export type FundRule = components['schemas']['MfRuleOut']
export type Advice = components['schemas']['MfAdviceOut']
export type HeldFund = components['schemas']['MfHoldingOut']
export type HeldCas = components['schemas']['MfCasOut']
export type FundGoal = components['schemas']['MfGoalOut']
export type FundGoalInput = components['schemas']['MfGoalIn']
export type SaleCost = components['schemas']['MfCostOut']
export type HeldLock = components['schemas']['MfLockOut']
export type FundBucket = components['schemas']['FundBucket']
export type FundVerdict = components['schemas']['FundVerdict']
export type FundReason = components['schemas']['FundReason']
export type WhenKind = components['schemas']['WhenKind']
export type WaitFor = components['schemas']['WaitFor']
export type Why = components['schemas']['Why']
export type RolePart = components['schemas']['Part']
export type TrackedIndex = components['schemas']['TrackedIndex']

const MUTUAL_FUNDS = ['mutual-funds'] as const

/** The fund rule's lists for each goal. They name no holding, so they read without the lock. */
export function useShortlists(enabled = true) {
  return useQuery({
    queryKey: [...MUTUAL_FUNDS, 'shortlists'],
    enabled,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/mutual-funds/shortlists')
      if (error || !response.ok) throw new Error('The fund lists could not be worked out.')
      return data
    },
  })
}

/** His goals and a verdict on each fund he holds. Behind the portfolio lock. */
export function useAdvice(enabled = true) {
  return useQuery({
    queryKey: [...MUTUAL_FUNDS, 'advice'],
    enabled,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/mutual-funds/advice')
      if (error || !response.ok) throw new Error('The verdicts on your funds could not be worked out.')
      return data
    },
  })
}

function useChange<Input, Output>(write: (input: Input) => Promise<Output>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: [...MUTUAL_FUNDS, 'advice'] })
    },
  })
}

export function useSetGoal() {
  return useChange(async ({ bucket, body }: { bucket: FundBucket; body: FundGoalInput }) => {
    const { data, error, response } = await api.PUT('/api/mutual-funds/goals/{bucket}', {
      params: { path: { bucket } },
      body,
    })
    if (error || !response.ok) throw refusal(error, 'The goal could not be saved.')
    return data
  })
}

export function useSetFundBucket() {
  return useChange(async ({ accountId, code, bucket }: { accountId: number; code: number; bucket: FundBucket | null }) => {
    const { error, response } = await api.PUT('/api/mutual-funds/holdings/{account_id}/{amfi_code}/bucket', {
      params: { path: { account_id: accountId, amfi_code: code } },
      body: { bucket },
    })
    if (error || !response.ok) throw refusal(error, 'The goal could not be changed.')
  })
}
