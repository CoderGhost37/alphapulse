import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'
import type { components } from './schema'

export type Rules = components['schemas']['RulesOut']
export type Rule = components['schemas']['RuleOut']
export type RuleSubject = components['schemas']['RuleSubjectOut']
export type RuleEvent = components['schemas']['RuleEventOut']
export type Evidence = components['schemas']['RuleEvidenceOut']
export type ConditionSpec = components['schemas']['ConditionSpecOut']
export type ConditionParameter = components['schemas']['ConditionParameterOut']
export type RuleInput = components['schemas']['RuleIn']
export type RuleCondition = components['schemas']['RuleCondition']
export type RuleScope = components['schemas']['RuleScope']
export type RulePhase = components['schemas']['RulePhase']
export type EvidenceUnit = components['schemas']['Unit']

const RULES = ['rules'] as const

function refusal(error: unknown, fallback: string): Error {
  if (typeof error === 'object' && error !== null && 'detail' in error) {
    const detail = error.detail
    if (typeof detail === 'string') return new Error(detail)
    if (Array.isArray(detail) && detail.length > 0) {
      const first: unknown = detail[0]
      if (typeof first === 'object' && first !== null && 'msg' in first && typeof first.msg === 'string') {
        return new Error(first.msg.replace(/^Value error, /, ''))
      }
    }
  }
  return new Error(fallback)
}

export function useRules() {
  return useQuery({
    queryKey: [...RULES, 'list'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/rules')
      if (error || !response.ok) throw new Error('The rules could not be loaded.')
      return data
    },
  })
}

export function useRuleEvents() {
  return useQuery({
    queryKey: [...RULES, 'events'],
    staleTime: 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/rules/events')
      if (error || !response.ok) throw new Error('The events could not be loaded.')
      return data
    },
  })
}

function useChange<Input>(write: (input: Input) => Promise<void>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: write,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: RULES }),
  })
}

export function useCreateRule() {
  return useChange(async (body: RuleInput) => {
    const { error, response } = await api.POST('/api/rules', { body })
    if (error || !response.ok) throw refusal(error, 'The rule could not be saved.')
  })
}

export function useReplaceRule() {
  return useChange(async ({ id, body }: { id: number; body: RuleInput }) => {
    const { error, response } = await api.PUT('/api/rules/{rule_id}', { params: { path: { rule_id: id } }, body })
    if (error || !response.ok) throw refusal(error, 'The rule could not be saved.')
  })
}

export function useDeleteRule() {
  return useChange(async (id: number) => {
    const { error, response } = await api.DELETE('/api/rules/{rule_id}', { params: { path: { rule_id: id } } })
    if (error || !response.ok) throw refusal(error, 'The rule could not be deleted.')
  })
}
