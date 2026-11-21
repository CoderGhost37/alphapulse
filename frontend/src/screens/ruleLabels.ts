import type { ConditionSpec, Evidence, EvidenceUnit, Rule, RulePhase, RuleScope } from '../api/rules'
import type { Calculation, CalculationInput } from '../components/CalculationDrawer'
import { formatExact, formatInr, formatIstDate, formatPercent, formatRatio } from '../lib/format'

export const SOURCE = 'Stored Upstox daily bars'

export const PHASE_NAMES: Record<RulePhase, string> = {
  armed: 'Armed',
  fired: 'Fired',
  cooling_down: 'Cooling down',
}

export const PHASE_HINTS: Record<RulePhase, string> = {
  armed: 'Fires the next session the condition occurs.',
  fired: 'Fired; waits for the condition to clear before it can fire again.',
  cooling_down: 'The condition cleared; silent until the cooldown has passed.',
}

export const SCOPE_NAMES: Record<RuleScope, string> = {
  instrument: 'One instrument',
  watchlist: 'Watchlist names in its book',
  holdings: 'Every holding with an open lot',
  candidates: 'Names in research or candidate state',
}

export const BOOK_NAMES = { long_term: 'Long-term', short_term: 'Short-term' } as const

/** A value from the rules engine, in its unit, through lib/format. */
export function formatFigure(value: string, unit: EvidenceUnit, signed = false): string {
  switch (unit) {
    case 'rupees':
      return formatInr(value)
    case 'percent':
      return formatPercent(value, { signed })
    case 'number':
      return formatRatio(value, 2)
    case 'multiple':
      return `${formatRatio(value, 2)}×`
    case 'shares':
    case 'sessions':
      return formatExact(value)
  }
}

/** A parameter as Kushagra set it, in its unit when it has one. */
export function formatParameter(value: unknown, unit: EvidenceUnit | null): string {
  const text = String(value)
  if (unit === 'rupees') return formatInr(text)
  if (unit === 'percent') return `${formatExact(text)}%`
  if (unit === 'multiple') return `${formatExact(text)}×`
  return text
}

/** "EMA cross: Fast EMA period 9, Slow EMA period 21, Direction up". */
export function describeCondition(spec: ConditionSpec | undefined, parameters: Record<string, unknown>): string {
  if (!spec) return 'Unknown condition'
  const parts = spec.parameters
    .filter((parameter) => parameter.name in parameters)
    .map((parameter) => `${parameter.title} ${formatParameter(parameters[parameter.name], parameter.unit)}`)
  return `${spec.label}: ${parts.join(', ')}`
}

export function describeScope(rule: Pick<Rule, 'scope' | 'symbol' | 'instrument_name' | 'isin' | 'book'>): string {
  if (rule.scope === 'instrument') return rule.symbol ?? rule.instrument_name ?? rule.isin ?? 'One instrument'
  if (rule.scope === 'watchlist') return `Watchlist, ${BOOK_NAMES[rule.book].toLowerCase()} book`
  return SCOPE_NAMES[rule.scope]
}

/** "EMA(9) ₹742.10 crossed above EMA(21) ₹741.05". */
export function comparisonText(evidence: Evidence): string {
  const { left, relation, right } = evidence.comparison
  const verb = relation.startsWith('crossed') ? relation : `is ${relation}`
  const signed = left.unit === 'percent'
  return `${left.label} ${formatFigure(left.value, left.unit, signed)} ${verb} ${right.label} ${formatFigure(right.value, right.unit, signed)}`
}

function stepInputs(inputs: Record<string, string>): string {
  return Object.entries(inputs)
    .map(([name, value]) => `${name.replaceAll('_', ' ')} ${formatExact(value)}`)
    .join(' · ')
}

/** The working behind one session's reading of a rule, for the CalculationDrawer. */
export function evidenceCalculation(evidence: Evidence, title: string, subject: string): Calculation {
  const inputs: CalculationInput[] = evidence.readings.map((reading) => ({
    name: `${reading.label}, ${formatIstDate(reading.day)}`,
    value: formatFigure(reading.value, reading.unit, reading.unit === 'percent'),
    source: SOURCE,
    asOf: reading.day,
  }))
  const steps = evidence.readings
    .filter((reading) => Object.keys(reading.inputs).length > 0)
    .map((reading) => ({
      description: `${reading.label} on ${formatIstDate(reading.day)}`,
      expression: stepInputs(reading.inputs),
      result: formatFigure(reading.value, reading.unit, reading.unit === 'percent'),
    }))
  steps.push({
    description: 'The comparison the rule makes',
    expression: comparisonText(evidence),
    result: evidence.comparison.relation,
  })
  return {
    title,
    result: { label: `${subject} on ${formatIstDate(evidence.day)}`, value: comparisonText(evidence) },
    formula: evidence.formula,
    inputs,
    steps,
  }
}
