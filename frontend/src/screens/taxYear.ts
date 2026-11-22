import type { ChargeLine, SetOffStep, YearTax, YearView } from '../api/taxDesk'
import type { Calculation, CalculationReference } from '../components/CalculationDrawer'
import { formatInr, formatPercent, signOfDecimal } from '../lib/format'
import { financialYear } from './taxLabels'

type Charge = ChargeLine['charge']

const LOSS_LABELS: Record<SetOffStep['loss'], string> = {
  short_this_year: 'This year’s net short-term loss',
  long_this_year: 'This year’s net long-term loss',
  short_carried: 'Short-term loss carried in',
  long_carried: 'Long-term loss carried in',
}

const SOURCE_LABELS: Record<YearView['items'][number]['source'], string> = {
  sale: 'This sale',
  sells: 'Sold this year',
  profile: 'Your profile',
}

export function chargeLabel(charge: Charge): string {
  const term = charge.term === 'long' ? 'Long-term' : 'Short-term'
  const rate = `${formatPercent(charge.rate_percent)}${charge.rate_from === 'slab' ? ' (your slab)' : ''}`
  const exempt = charge.exemption === null ? '' : `, ${formatInr(charge.exemption)} a year exempt`
  return `${term} at ${rate}${exempt}`
}

export function isNegative(value: string): boolean {
  return signOfDecimal(value, 4) === 'down'
}

export function unsigned(value: string): string {
  return value.replace(/^-/, '')
}

function ruleReferences(year: YearView): CalculationReference[] {
  return year.rules.flatMap((rule) => rule.sources.map((source) => ({ label: `${rule.code}: ${rule.section}`, href: source.url, detail: source.passage })))
}

/** The sale's tax as the headline shows it: never below zero, a loss saying what it saves. */
export function saleTaxText(year: YearView): string {
  if (year.sale_tax === null) return 'Cannot estimate'
  return isNegative(year.sale_tax) ? formatInr('0') : formatInr(year.sale_tax)
}

export function stepText(step: SetOffStep): string {
  return `${LOSS_LABELS[step.loss]} of ${formatInr(step.amount)} set off against ${chargeLabel(step.against).toLowerCase()}`
}

function yearTaxSteps(label: string, tax: YearTax) {
  return [
    ...tax.steps.map((step) => ({ description: `${label}: ${stepText(step)}`, expression: `rule ${step.rule}`, result: formatInr(step.amount) })),
    ...tax.charges.map((line) => ({
      description: `${label}: ${chargeLabel(line.charge)}, gains less its own losses, then other losses set off${line.charge.exemption === null ? '' : ' and the exemption'}`,
      expression: `(${formatInr(line.gains)} − ${formatInr(line.netted)} − ${formatInr(line.set_off)} − ${formatInr(line.exemption_used)}) × ${formatPercent(line.charge.rate_percent)}`,
      result: formatInr(line.tax),
    })),
    {
      description: `${label}: tax, surcharge and cess`,
      expression: `${formatInr(tax.tax)} + ${formatInr(tax.surcharge)} + ${formatInr(tax.cess)}`,
      result: tax.total === null ? 'Cannot estimate' : formatInr(tax.total),
    },
  ]
}

export function saleTaxCalculation(year: YearView, name: string, profileAsOf: string): Calculation {
  const fy = financialYear(year.financial_year)
  const steps = [...yearTaxSteps('Without the sale', year.without_sale), ...yearTaxSteps('With the sale', year.with_sale)]
  for (const reason of year.cannot_estimate) steps.push({ description: `Cannot estimate: ${reason}`, expression: '', result: 'Left out' })
  if (year.profile_note) steps.push({ description: year.profile_note, expression: '', result: formatInr('0') })
  for (const rule of year.rules) {
    steps.push({
      description: `Rule ${rule.code}: ${rule.says}${rule.note ? ` ${rule.note}` : ''}`,
      expression: `Section ${rule.section}`,
      result: rule.status === 'verified' ? 'Verified' : 'Needs review',
    })
  }
  steps.push({
    description:
      year.sale_tax !== null && isNegative(year.sale_tax)
        ? `The sale lowers the year’s tax by ${formatInr(unsigned(year.sale_tax))}, so its own tax is nil`
        : 'What the sale adds to the year’s tax',
    expression: `${formatInr(year.with_sale.total)} − ${formatInr(year.without_sale.total)}`,
    result: year.sale_tax === null ? 'Cannot estimate' : formatInr(year.sale_tax, { signed: true }),
  })
  return {
    title: `Estimated tax, ${fy} after set-off`,
    result: { label: name, value: saleTaxText(year) },
    formula:
      'tax of the year with the sale − tax of the year without it. Each year nets gains and losses taxed alike first. A net loss is then set off, this year’s before the losses carried in, each where it saves the most tax; a long-term loss only against long-term gains; the ₹1.25 lakh exemption after set-off.',
    inputs: [
      ...year.items.map((item) => ({
        name: `${SOURCE_LABELS[item.source]}: ${item.what}`,
        value: formatInr(item.gain, { signed: true }),
        source: item.charge === null ? `Cannot estimate: ${item.cannot_estimate ?? 'no rate'}` : chargeLabel(item.charge),
        asOf: profileAsOf,
      })),
      { name: 'Short-term loss carried in', value: formatInr(year.short_carried_in), source: 'Your tax profile, Settings', asOf: profileAsOf },
      { name: 'Long-term loss carried in', value: formatInr(year.long_carried_in), source: 'Your tax profile, Settings', asOf: profileAsOf },
    ],
    steps,
    references: ruleReferences(year),
  }
}

