import { Receipt } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useHoldings, type LotTerm } from '../api/holdings'
import {
  realisedCsvUrl,
  useRealised,
  useSellPreview,
  type Bucket,
  type Estimate,
  type ExemptionUsed,
  type LoadWait,
  type Preview,
  type PreviewLot,
  type Realised,
  type RealisedPart,
  type Wait,
} from '../api/taxDesk'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer, type CalculationReference } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { formatInr, formatIstDate, formatPercent, formatQuantity, formatRate, signOfDecimal } from '../lib/format'
import { period } from './exitLoadLabels'
import styles from './Ledger.module.css'
import { accountName } from './ledgerLabels'
import { ASSET_CLASS_LABELS, financialYear } from './taxLabels'
import desk from './TaxDeskScreen.module.css'
import { Figure } from './TaxFigure'
import { carriesForward, saleTaxCalculation, saleTaxText, yearTaxCalculation } from './taxYear'
import { YearSection, YearTaxLines } from './TaxYearView'

const LEDGER = 'Ledger, replayed into FIFO lots with this sale added'
const PROFILE = 'Your tax profile, Settings'
const DISCLAIMER = 'An estimate from the stored, verified rules and your tax profile, not tax advice. Confirm with a chartered accountant before you act. Nothing here sells, delays a sale or suggests one.'

type Open = (calculation: Calculation) => void

function termText(term: LotTerm): string {
  if (term.term === null) return 'No term'
  return term.term === 'long' ? 'Long-term' : 'Short-term'
}

function TermBadge({ term }: { term: LotTerm }) {
  if (term.term === null) return <StatusBadge status="warning" label="No term" />
  return <StatusBadge status={term.term === 'long' ? 'ok' : 'estimated'} label={termText(term)} />
}

function classLabel(value: string | null): string {
  if (value === null) return 'Class not settled'
  return ASSET_CLASS_LABELS[value as keyof typeof ASSET_CLASS_LABELS] ?? value
}

function ruleReferences(bucket: Bucket): CalculationReference[] {
  const rule = bucket.rule
  return rule.sources.map((source) => ({
    label: source.url,
    href: source.url,
    detail: source.passage,
  }))
}

function hasLoad(part: { exit_load: string }): boolean {
  return signOfDecimal(part.exit_load, 4) === 'up'
}

function loadReferences(preview: Pick<Preview, 'exit_load_sources'>): CalculationReference[] {
  return preview.exit_load_sources.map((source) => ({ label: source.title, href: source.url, detail: source.passage }))
}

function partCalculation(part: PreviewLot | RealisedPart, name: string, references: CalculationReference[] = []): Calculation {
  const load = hasLoad(part)
  const steps = [
    load
      ? {
          description: 'Proceeds less sale fees and exit load, the consideration received, less cost and buying fees',
          expression: `${formatInr(part.proceeds)} − ${formatInr(part.sale_fees)} − ${formatInr(part.exit_load)} − ${formatInr(part.cost)} − ${formatInr(part.acquisition_fees)}`,
          result: formatInr(part.gain, { signed: true }),
        }
      : {
          description: 'Proceeds less sale fees, less cost and buying fees',
          expression: `${formatInr(part.proceeds)} − ${formatInr(part.sale_fees)} − ${formatInr(part.cost)} − ${formatInr(part.acquisition_fees)}`,
          result: formatInr(part.gain, { signed: true }),
        },
  ]
  const term = part.term
  steps.push({
    description:
      term.term === null
        ? `No term: ${term.reason ?? 'no rule could be chosen.'}`
        : term.long_term_from === null
          ? `${termText(term)} under rule ${term.rule_code}, whatever the holding period.`
          : `${termText(term)} under rule ${term.rule_code}: long-term for a sale from ${formatIstDate(term.long_term_from)}.`,
    expression: `Bought ${formatIstDate(part.acquired_on)}, sold ${formatIstDate(part.sold_on)}`,
    result: termText(term),
  })
  return {
    title: 'Gain on one lot',
    result: { label: name, value: formatInr(part.gain, { signed: true }) },
    formula: load
      ? 'proceeds share − sale fees − exit load − cost share − buying fees. The fund pays the NAV less the exit load, so the consideration received is net of it and the load comes off the gain once.'
      : 'proceeds share − sale fees − cost share − buying fees. A share is the lot’s part by cumulative rounding, as the lot engine shares it.',
    inputs: [
      { name: 'Units taken from the lot', value: formatQuantity(part.quantity), source: part.origin, asOf: part.acquired_on },
      { name: 'Proceeds share', value: formatInr(part.proceeds), source: 'Quantity × price, shared over the lots sold', asOf: part.sold_on },
      { name: 'Sale fees share', value: formatInr(part.sale_fees), source: LEDGER, asOf: part.sold_on },
      ...(load ? [{ name: 'Exit load', value: formatInr(part.exit_load), source: 'The scheme’s exit load schedule, by this lot’s allotment date', asOf: part.sold_on }] : []),
      { name: 'Cost share', value: formatInr(part.cost), source: LEDGER, asOf: part.acquired_on },
      { name: 'Buying fees share', value: formatInr(part.acquisition_fees), source: LEDGER, asOf: part.acquired_on },
    ],
    steps,
    references: load ? references : [],
  }
}

function lotLoadCalculation(lot: PreviewLot, preview: Preview): Calculation {
  const load = lot.load
  const schedule = preview.exit_load
  const name = preview.symbol ?? preview.name
  if (load === null || schedule === null) {
    return { title: 'Exit load on one lot', result: { label: lot.origin, value: 'Not entered' }, formula: '', inputs: [], steps: [{ description: preview.exit_load_note ?? 'No exit load is entered for this scheme.', result: '–' }] }
  }
  const tier =
    load.tier_within === null
      ? `Past the last tier, ${period(schedule.tiers[schedule.tiers.length - 1]?.within ?? 0, schedule.unit)} after allotment: nil`
      : `Within ${period(load.tier_within, schedule.unit)} of allotment on ${formatIstDate(lot.acquired_on)}, which runs to ${formatIstDate(load.tier_ends_on)}: ${formatRate(load.percent)}`
  const steps = [
    { description: tier, expression: `Allotted ${formatIstDate(lot.acquired_on)}, redeemed ${formatIstDate(lot.sold_on)}`, result: formatRate(load.percent) },
    { description: 'Load on this lot’s share of the proceeds, half to even to 4 places', expression: `${formatInr(lot.proceeds)} × ${formatRate(load.percent)}`, result: formatInr(load.amount) },
  ]
  if (load.changes_on !== null && load.next_amount !== null) {
    steps.push({
      description: `From ${formatIstDate(load.changes_on)}, in ${load.days_to_change} ${load.days_to_change === 1 ? 'day' : 'days'}, the load is ${formatRate(load.next_percent)} at the same price`,
      expression: `${formatInr(lot.proceeds)} × ${formatRate(load.next_percent)}`,
      result: formatInr(load.next_amount),
    })
  }
  if (schedule.note) steps.push({ description: `Not applied: ${schedule.note}`, expression: '', result: 'Shown only' })
  return {
    title: 'Exit load on one lot',
    result: { label: `${name}, ${lot.origin}`, value: formatInr(load.amount) },
    formula: 'proceeds share × the tier’s load. The tier is the first whose period from the lot’s own allotment date covers the sale date; the last day of a period counts as within it.',
    inputs: [
      { name: 'Proceeds share', value: formatInr(lot.proceeds), source: 'Quantity × price, shared over the lots sold', asOf: lot.sold_on },
      { name: 'Schedule', value: schedule.summary, source: `Entered from the scheme document, ${schedule.document_url}`, asOf: schedule.checked_on },
    ],
    steps,
    references: [{ label: 'Scheme document', href: schedule.document_url, detail: `Checked on ${formatIstDate(schedule.checked_on)}.` }, ...loadReferences(preview)],
  }
}

function loadTotalCalculation(preview: Preview): Calculation {
  const lots = preview.lots.filter((lot) => !lot.locked && lot.load !== null)
  return {
    title: 'Exit load',
    result: { label: preview.symbol ?? preview.name, value: formatInr(preview.exit_load_total) },
    formula: 'Σ exit load on each sellable lot, each by its own allotment date. Proceeds after load = proceeds − sale fees − exit load.',
    inputs: lots.map((lot) => ({
      name: lot.origin,
      value: `${formatInr(lot.load?.amount)} (${formatRate(lot.load?.percent)})`,
      source: preview.exit_load?.summary ?? 'Exit load schedule',
      asOf: preview.exit_load?.checked_on ?? preview.as_of,
    })),
    steps: [
      { description: 'Exit load on each lot, added', expression: lots.length ? lots.map((lot) => formatInr(lot.load?.amount)).join(' + ') : 'No lot', result: formatInr(preview.exit_load_total) },
      {
        description: 'Proceeds of the sellable lots less sale fees and exit load',
        expression: `${formatInr(preview.proceeds)} − fees − ${formatInr(preview.exit_load_total)}`,
        result: formatInr(preview.proceeds_after_load),
      },
      {
        description: `The load comes off each lot’s gain: SEBI sets the repurchase price at the NAV less the exit load, and the Income-tax Act computes the gain from the consideration received. Sources read on ${formatIstDate(preview.exit_load_sources_read_on)}.`,
        expression: '',
        result: 'Gain after load',
      },
    ],
    references: loadReferences(preview),
  }
}

function loadWaitCalculation(wait: LoadWait, preview: Preview): Calculation {
  return {
    title: 'Waiting for an exit load to fall',
    result: { label: `Waiting ${wait.days} ${wait.days === 1 ? 'day' : 'days'}, to ${formatIstDate(wait.on)}`, value: formatInr(wait.change, { signed: true }) },
    formula: 'exit load on the later date − exit load on the sale date, for the lots named, at the same price',
    inputs: [
      { name: 'Exit load on the sale date', value: formatInr(wait.load_now), source: 'This preview', asOf: preview.sale_date },
      { name: `Exit load on ${formatIstDate(wait.on)}`, value: formatInr(wait.load_then), source: 'The next tier of each lot', asOf: wait.on },
    ],
    steps: [
      ...wait.lots.map((lot) => ({ description: `Next tier from ${formatIstDate(wait.on)}: ${lot}`, expression: '', result: 'Lower load then' })),
      { description: `${preview.price_note} Information only: nothing is delayed or sold.`, expression: `${formatInr(wait.load_then)} − ${formatInr(wait.load_now)}`, result: formatInr(wait.change, { signed: true }) },
    ],
  }
}

function bucketCalculation(bucket: Bucket, profileAsOf: string): Calculation {
  const rule = bucket.rule
  const exemption = bucket.exemption
  const steps = [
    {
      description: `Net gain of the ${bucket.parts} ${bucket.parts === 1 ? 'part' : 'parts'} under this rule, never below zero`,
      expression: `max(${formatInr(bucket.net_gain, { signed: true })}, 0)`,
      result: formatInr(bucket.net_gain.startsWith('-') ? '0' : bucket.net_gain),
    },
  ]
  if (exemption) {
    steps.push(
      {
        description: 'Exemption left: the yearly amount less what was used before',
        expression: `${formatInr(exemption.amount)} − ${formatInr(exemption.used_before)}`,
        result: formatInr(exemption.available),
      },
      {
        description: 'Exemption used here, up to the gain',
        expression: `min(${formatInr(exemption.available)}, gain)`,
        result: formatInr(exemption.used),
      },
    )
  }
  steps.push({
    description: `Taxable at ${formatPercent(bucket.rate_percent)}, rounded half to even to 4 places`,
    expression: `${formatInr(bucket.taxable)} × ${formatPercent(bucket.rate_percent)}`,
    result: formatInr(bucket.tax),
  })
  const verified = rule.verified_on ? `verified on ${formatIstDate(rule.verified_on)}` : 'not verified'
  return {
    title: `Tax under section ${rule.section}`,
    result: { label: `Rule ${rule.code}`, value: formatInr(bucket.tax) },
    formula: exemption ? '(max(net gain, 0) − exemption used) × rate' : 'max(net gain, 0) × rate',
    inputs: [
      { name: 'Rule', value: rule.code, source: `Stored tax rule, ${verified}`, asOf: rule.verified_on ?? profileAsOf },
      {
        name: 'Rate',
        value: formatPercent(bucket.rate_percent),
        source: bucket.rate_from === 'slab' ? `${PROFILE}: the rule taxes at your slab` : `The rule’s stated rate`,
        asOf: bucket.rate_from === 'slab' ? profileAsOf : (rule.verified_on ?? profileAsOf),
      },
      ...(exemption
        ? [{ name: 'Yearly exemption', value: formatInr(exemption.amount), source: 'The rule’s exemption, shared across the year', asOf: rule.verified_on ?? profileAsOf }]
        : []),
    ],
    steps,
    references: ruleReferences(bucket),
  }
}

function totalCalculation(estimate: Estimate, profileAsOf: string, name: string): Calculation {
  const steps = [
    {
      description: 'Tax under each rule, added',
      expression: estimate.buckets.length ? estimate.buckets.map((bucket) => formatInr(bucket.tax)).join(' + ') : 'No rule',
      result: formatInr(estimate.tax),
    },
    {
      description: `Surcharge at ${formatPercent(estimate.surcharge_percent)} of the tax, as your profile states`,
      expression: `${formatInr(estimate.tax)} × ${formatPercent(estimate.surcharge_percent)}`,
      result: formatInr(estimate.surcharge),
    },
    {
      description: `Cess at ${formatPercent(estimate.cess_percent)} of tax and surcharge`,
      expression: `(${formatInr(estimate.tax)} + ${formatInr(estimate.surcharge)}) × ${formatPercent(estimate.cess_percent)}`,
      result: formatInr(estimate.cess),
    },
    {
      description: 'Tax, surcharge and cess',
      expression: `${formatInr(estimate.tax)} + ${formatInr(estimate.surcharge)} + ${formatInr(estimate.cess)}`,
      result: formatInr(estimate.covered_total),
    },
  ]
  for (const reason of estimate.cannot_estimate) {
    steps.push({ description: `Cannot estimate: ${reason}`, expression: '', result: 'Left out' })
  }
  return {
    title: 'This sale alone, before set-off',
    result: { label: name, value: estimate.total === null ? 'Cannot estimate' : formatInr(estimate.total) },
    formula: 'Σ tax per rule; surcharge = tax × surcharge %; cess = (tax + surcharge) × cess %. Taken alone: a rule’s net loss is not set off against another rule’s gain or the year’s, and no carried-forward loss is used. The estimated tax is the year after set-off.',
    inputs: [
      ...estimate.buckets.map((bucket) => ({
        name: `Rule ${bucket.rule.code}`,
        value: formatInr(bucket.tax),
        source: `Section ${bucket.rule.section}`,
        asOf: bucket.rule.verified_on ?? profileAsOf,
      })),
      { name: 'Surcharge', value: formatPercent(estimate.surcharge_percent), source: PROFILE, asOf: profileAsOf },
      { name: 'Cess', value: formatPercent(estimate.cess_percent), source: PROFILE, asOf: profileAsOf },
    ],
    steps,
    references: estimate.buckets.flatMap(ruleReferences),
  }
}

function exemptionCalculation(used: ExemptionUsed, buckets: readonly Bucket[], profileAsOf: string): Calculation {
  const bucket = buckets.find((item) => item.exemption !== null)
  const steps = [
    {
      description: 'Long-term gains under an exemption rule already realised this year',
      expression: `${formatInr(used.from_profile, { signed: true })} from the profile + ${formatInr(used.from_sells, { signed: true })} from ${used.sells} stored ${used.sells === 1 ? 'sell' : 'sells'}`,
      result: formatInr(used.used),
    },
  ]
  if (bucket?.exemption) {
    steps.push({
      description: 'Left for this sale',
      expression: `${formatInr(bucket.exemption.amount)} − ${formatInr(bucket.exemption.used_before)}`,
      result: formatInr(bucket.exemption.available),
    })
  }
  if (used.profile_note) steps.push({ description: used.profile_note, expression: '', result: formatInr('0') })
  if (used.unknown) steps.push({ description: used.unknown, expression: '', result: 'Not known' })
  return {
    title: `Section 112A exemption, ${financialYear(used.financial_year)}`,
    result: {
      label: 'Left before this sale',
      value: used.unknown ? 'Not known' : bucket?.exemption ? formatInr(bucket.exemption.available) : 'No long-term equity gain here',
    },
    formula: 'yearly exemption − (realised in the profile + net long-term equity gains of stored sells this year)',
    inputs: [
      { name: 'Realised, from the profile', value: formatInr(used.from_profile, { signed: true }), source: PROFILE, asOf: profileAsOf },
      { name: 'Realised, from stored sells', value: formatInr(used.from_sells, { signed: true }), source: 'Ledger matches this financial year', asOf: profileAsOf },
    ],
    steps,
    references: bucket ? ruleReferences(bucket) : [],
  }
}

function waitCalculation(wait: Wait, preview: Preview): Calculation {
  return {
    title: 'Waiting for a lot to turn long-term',
    result: {
      label: `Waiting ${wait.days} ${wait.days === 1 ? 'day' : 'days'}, to ${formatIstDate(wait.on)}`,
      value: wait.change === null ? 'Cannot estimate' : formatInr(wait.change, { signed: true }),
    },
    formula: 'total tax on the later date − total tax on the sale date, at the same price',
    inputs: [
      { name: 'Total tax on the sale date', value: formatInr(wait.total_now), source: 'This preview', asOf: preview.sale_date },
      { name: `Total tax on ${formatIstDate(wait.on)}`, value: formatInr(wait.total_then), source: 'The same sale worked again on that date', asOf: wait.on },
    ],
    steps: [
      ...wait.lots.map((lot) => ({ description: `Long-term from ${formatIstDate(wait.on)}: ${lot}`, expression: '', result: 'Long-term then' })),
      {
        description: wait.reason ?? `${preview.price_note} Information only: nothing is delayed or sold.`,
        expression: wait.change === null ? '' : `${formatInr(wait.total_then)} − ${formatInr(wait.total_now)}`,
        result: wait.change === null ? 'Cannot estimate' : formatInr(wait.change, { signed: true }),
      },
    ],
  }
}

function proceedsCalculation(preview: Preview): Calculation {
  const price = preview.price
  const source = price.source === 'entered' ? 'Entered for this preview' : price.source === 'nav' ? 'AMFI NAV' : 'Stored Upstox daily close'
  return {
    title: 'Proceeds',
    result: { label: preview.symbol ?? preview.name, value: formatInr(preview.proceeds) },
    formula: 'quantity × price, rounded half to even to 4 places, before any sale charges or exit load',
    inputs: [
      { name: 'Quantity', value: formatQuantity(preview.quantity), source: 'Entered for this preview', asOf: preview.as_of },
      { name: 'Price', value: formatInr(price.value), source, asOf: price.day ?? preview.as_of, stale: price.stale !== null },
    ],
    steps: [
      { description: price.stale ?? 'Shared over the lots sold by cumulative rounding.', expression: `${formatQuantity(preview.quantity)} × ${formatInr(price.value)}`, result: formatInr(preview.proceeds) },
    ],
  }
}

function TaxCell({ part, locked, lockedUntil }: { part: PreviewLot | RealisedPart; locked?: boolean; lockedUntil?: string | null }) {
  if (locked) return <span className={desk.reason}>Locked until {formatIstDate(lockedUntil ?? null)}: cannot be sold before then</span>
  if (part.tax === 'cannot_estimate') return <span className={desk.reason}>Cannot estimate: {part.cannot_estimate}</span>
  return <StatusBadge status="estimated" label="In the estimate" />
}

function lotColumns(show: Open, preview: Preview): readonly Column<PreviewLot>[] {
  const name = preview.symbol ?? preview.name
  const references = loadReferences(preview)
  const loadColumn: Column<PreviewLot> = {
    id: 'load',
    header: 'Exit load',
    numeric: true,
    cell: (lot) =>
      lot.load === null ? (
        '–'
      ) : (
        <div className={desk.load}>
          <Figure open={() => show(lotLoadCalculation(lot, preview))} name={`Exit load on the lot ${lot.origin}, how was this calculated`}>
            {formatInr(lot.load.amount)}
          </Figure>
          <span className={styles.origin}>
            {formatRate(lot.load.percent)}
            {lot.load.changes_on !== null &&
              `, ${formatRate(lot.load.next_percent)} from ${formatIstDate(lot.load.changes_on)} (${lot.load.days_to_change} ${lot.load.days_to_change === 1 ? 'day' : 'days'})`}
          </span>
        </div>
      ),
  }
  return [
    {
      id: 'lot',
      header: 'Lot',
      cell: (lot) => (
        <div className={styles.stack}>
          <span>{lot.origin}</span>
          <span className={styles.badges}>
            <TermBadge term={lot.term} />
            {lot.locked && <StatusBadge status="warning" label="ELSS lock" />}
            {lot.term.recheck_due && <StatusBadge status="warning" label="Re-check due" />}
          </span>
        </div>
      ),
    },
    { id: 'quantity', header: 'Units', numeric: true, cell: (lot) => formatQuantity(lot.quantity) },
    { id: 'proceeds', header: 'Proceeds share', numeric: true, cell: (lot) => formatInr(lot.proceeds) },
    { id: 'cost', header: 'Cost with fees', numeric: true, cell: (lot) => `${formatInr(lot.cost)} + ${formatInr(lot.acquisition_fees)}` },
    {
      id: 'gain',
      header: 'Gain',
      numeric: true,
      cell: (lot) => (
        <Figure open={() => show(partCalculation(lot, name, references))} name={`Gain on the lot ${lot.origin}, how was this calculated`}>
          <Change kind="inr" value={lot.gain} />
        </Figure>
      ),
    },
    {
      id: 'held',
      header: 'Held',
      cell: (lot) => (
        <div className={styles.stack}>
          <span>
            {lot.months_held} {lot.months_held === 1 ? 'month' : 'months'} ({lot.days_held} days)
          </span>
          <span className={styles.codes}>
            {lot.term.long_term_from === null
              ? lot.term.term === null
                ? 'No long-term date'
                : 'Never long-term'
              : lot.days_to_long_term === 0
                ? 'Long-term already'
                : `Long-term in ${lot.days_to_long_term} ${lot.days_to_long_term === 1 ? 'day' : 'days'}, ${formatIstDate(lot.term.long_term_from)}`}
          </span>
        </div>
      ),
    },
    ...(preview.exit_load !== null ? [loadColumn] : []),
    { id: 'tax', header: 'Tax', cell: (lot) => <TaxCell part={lot} locked={lot.locked} lockedUntil={lot.locked_until} /> },
  ]
}

function bucketColumns(show: Open, profileAsOf: string): readonly Column<Bucket>[] {
  return [
    {
      id: 'rule',
      header: 'Rule',
      cell: (bucket) => (
        <div className={styles.company}>
          <span>Section {bucket.rule.section}</span>
          <span className={styles.codes}>{bucket.rule.code}</span>
        </div>
      ),
    },
    { id: 'net', header: 'Net gain', numeric: true, cell: (bucket) => <Change kind="inr" value={bucket.net_gain} /> },
    { id: 'exempt', header: 'Exemption used', numeric: true, cell: (bucket) => (bucket.exemption ? formatInr(bucket.exemption.used) : '–') },
    { id: 'taxable', header: 'Taxable', numeric: true, cell: (bucket) => formatInr(bucket.taxable) },
    { id: 'rate', header: 'Rate', numeric: true, cell: (bucket) => `${formatPercent(bucket.rate_percent)}${bucket.rate_from === 'slab' ? ' (slab)' : ''}` },
    {
      id: 'tax',
      header: 'Tax',
      numeric: true,
      cell: (bucket) => (
        <Figure open={() => show(bucketCalculation(bucket, profileAsOf))} name={`Tax under rule ${bucket.rule.code}, how was this calculated`}>
          {formatInr(bucket.tax)}
        </Figure>
      ),
    },
  ]
}

function EstimateNotes({ estimate }: { estimate: Estimate }) {
  if (estimate.cannot_estimate.length === 0) return null
  return (
    <section className={styles.reasons} aria-label="Cannot estimate">
      <h3 className={styles.subhead}>Cannot estimate</h3>
      <ul>
        {estimate.cannot_estimate.map((reason) => (
          <li key={reason}>Cannot estimate: {reason}</li>
        ))}
      </ul>
      {estimate.buckets.length > 0 && <p>The figures shown cover only the other lots, so no total is given.</p>}
    </section>
  )
}

function PreviewResult({ preview, show }: { preview: Preview; show: Open }) {
  const estimate = preview.estimate
  const profileAsOf = preview.profile.updated_at
  const name = preview.symbol ?? preview.name
  const short = preview.totals.find((total) => total.term === 'short')
  const long = preview.totals.find((total) => total.term === 'long')
  const unsettled = preview.totals.find((total) => total.term === null)
  const hasExemption = estimate.buckets.some((bucket) => bucket.exemption !== null)
  const sellable = preview.totals.length > 0
  const price = preview.price
  return (
    <section className={desk.result} aria-label="Sell preview result">
      <p>
        Selling {formatQuantity(preview.quantity)} of <strong>{preview.name}</strong> from {accountName(preview.account)} on {formatIstDate(preview.sale_date)}, FIFO.{' '}
        {preview.tax_asset_class ? classLabel(preview.tax_asset_class) : 'No tax class'}.
      </p>
      <p className={styles.hint}>
        Price {formatInr(price.value)}:{' '}
        {price.source === 'entered' ? 'entered for this preview' : `${price.source === 'nav' ? 'the NAV' : 'the close'} on ${formatIstDate(price.day)}, the latest stored`}
        .
      </p>
      {price.stale && <p className={styles.error}>{price.stale}</p>}
      {preview.tax_class_reason && <p className={styles.error}>{preview.tax_class_reason}</p>}
      {preview.locked_note && (
        <p role="note" className={desk.warning}>
          {preview.locked_note}
        </p>
      )}

      <dl className={styles.summary}>
        <div>
          <dt>Proceeds</dt>
          <dd>
            <Figure open={() => show(proceedsCalculation(preview))} name="Proceeds, how was this calculated">
              {formatInr(preview.proceeds)}
            </Figure>
          </dd>
        </div>
        {preview.exit_load !== null && (
          <>
            <div>
              <dt>Exit load</dt>
              <dd>
                <Figure open={() => show(loadTotalCalculation(preview))} name="Exit load, how was this calculated">
                  {formatInr(preview.exit_load_total)}
                </Figure>
              </dd>
            </div>
            <div>
              <dt>Proceeds after load</dt>
              <dd className="tabular">{formatInr(preview.proceeds_after_load)}</dd>
            </div>
          </>
        )}
        <div>
          <dt>Short-term gain</dt>
          <dd className="tabular">{short ? <Change kind="inr" value={short.gain} /> : '–'}</dd>
        </div>
        <div>
          <dt>Long-term gain</dt>
          <dd className="tabular">{long ? <Change kind="inr" value={long.gain} /> : '–'}</dd>
        </div>
        {unsettled && (
          <div>
            <dt>Gain with no term</dt>
            <dd className="tabular">
              <Change kind="inr" value={unsettled.gain} />
            </dd>
          </div>
        )}
        <div>
          <dt>Estimated tax</dt>
          <dd>
            <Figure open={() => show(saleTaxCalculation(preview.year, name, profileAsOf))} name="Estimated tax, how was this calculated">
              {!sellable ? 'Nothing sellable' : saleTaxText(preview.year)}
            </Figure>
          </dd>
        </div>
        <div>
          <dt>Alone, before set-off</dt>
          <dd>
            <Figure open={() => show(totalCalculation(estimate, profileAsOf, name))} name="This sale alone, how was this calculated">
              {!sellable ? 'Nothing sellable' : estimate.total === null ? 'Cannot estimate' : formatInr(estimate.total)}
            </Figure>
          </dd>
        </div>
        <div>
          <dt>112A exemption left, {financialYear(preview.financial_year)}</dt>
          <dd>
            <Figure open={() => show(exemptionCalculation(preview.exemption, estimate.buckets, profileAsOf))} name="Exemption left, how was this calculated">
              {preview.exemption.unknown
                ? 'Not known'
                : hasExemption
                  ? formatInr(estimate.buckets.find((bucket) => bucket.exemption)?.exemption?.available)
                  : 'Not used by this sale'}
            </Figure>
          </dd>
        </div>
      </dl>

      <EstimateNotes estimate={estimate} />

      {sellable && <YearSection year={preview.year} name={name} profileAsOf={profileAsOf} show={show} />}

      {preview.waiting.length > 0 && (
        <section className={styles.reasons} aria-label="Waiting">
          <h3 className={styles.subhead}>Waiting</h3>
          <ul>
            {preview.waiting.map((wait) => (
              <li key={wait.on}>
                <Figure open={() => show(waitCalculation(wait, preview))} name={`Waiting ${wait.days} days, how was this calculated`} inline>
                  {wait.change === null
                    ? `Waiting ${wait.days} ${wait.days === 1 ? 'day' : 'days'}: cannot estimate the change`
                    : `Waiting ${wait.days} ${wait.days === 1 ? 'day' : 'days'} changes tax by ${formatInr(wait.change, { signed: true })}`}
                </Figure>{' '}
                to {formatIstDate(wait.on)}.
              </li>
            ))}
          </ul>
          <p>{preview.price_note} Information only: the app never delays or places a sale.</p>
        </section>
      )}

      {preview.load_waiting.length > 0 && (
        <section className={styles.reasons} aria-label="Exit load waiting">
          <h3 className={styles.subhead}>Exit load</h3>
          <ul>
            {preview.load_waiting.map((wait) => (
              <li key={wait.on}>
                <Figure open={() => show(loadWaitCalculation(wait, preview))} name={`Exit load waiting ${wait.days} days, how was this calculated`} inline>
                  {`Waiting ${wait.days} ${wait.days === 1 ? 'day' : 'days'} changes exit load by ${formatInr(wait.change, { signed: true })}`}
                </Figure>{' '}
                to {formatIstDate(wait.on)}.
              </li>
            ))}
          </ul>
          <p>{preview.price_note} Information only: the app never delays or places a sale.</p>
        </section>
      )}

      {preview.exit_load_note && (
        <p className={styles.hint}>
          {preview.exit_load_note}{' '}
          {preview.amfi_code !== null && (
            <Link to={`/funds/${preview.amfi_code}`} className={styles.link}>
              Enter the exit load
            </Link>
          )}
        </p>
      )}
      {preview.exit_load && (
        <p className={styles.hint}>
          Exit load: {preview.exit_load.summary} Gains are after it, since the fund pays the NAV less the load.{' '}
          {preview.exit_load.note && <>Not applied: {preview.exit_load.note.replace(/\.$/, '')}. </>}
          <a href={preview.exit_load.document_url} className={styles.link} target="_blank" rel="noreferrer noopener">
            Scheme document
          </a>
          , checked {formatIstDate(preview.exit_load.checked_on)}.{' '}
          {preview.amfi_code !== null && (
            <Link to={`/funds/${preview.amfi_code}`} className={styles.link}>
              Open the scheme
            </Link>
          )}
        </p>
      )}

      <h3 className={styles.subhead}>Lots used</h3>
      <DataTable caption="Lots used" columns={lotColumns(show, preview)} rows={preview.lots} rowKey={(lot) => lot.origin} stacked />
      <h3 className={styles.subhead}>This sale alone, by rule, before set-off</h3>
      <DataTable
        caption="Tax by rule, this sale alone"
        columns={bucketColumns(show, profileAsOf)}
        rows={estimate.buckets}
        rowKey={(bucket) => bucket.rule.code}
        stacked
        empty={<p className={styles.hint}>No lot here can be estimated.</p>}
      />
      <p className={styles.hint}>
        Slab {formatPercent(preview.profile.slab_percent)}, surcharge {formatPercent(preview.profile.surcharge_percent)} and cess {formatPercent(preview.profile.cess_percent)} from your{' '}
        <Link to="/settings" className={styles.link}>
          tax profile
        </Link>
        .
      </p>
    </section>
  )
}

interface Choice {
  accountId: number
  key: string
  label: string
  held: string
}

function PreviewCard({ show }: { show: Open }) {
  const holdings = useHoldings()
  const preview = useSellPreview()
  const [picked, setPicked] = useState('')
  const [quantity, setQuantity] = useState('')
  const [saleDate, setSaleDate] = useState('')
  const [price, setPrice] = useState('')
  const data = holdings.data
  const choices: Choice[] = (data?.accounts ?? []).flatMap((group) =>
    group.holdings
      .filter((holding) => holding.open_lots > 0)
      .map((holding) => ({
        accountId: group.account.id,
        key: holding.key,
        label: `${holding.symbol ?? holding.name} · ${accountName(group.account)} · ${formatQuantity(holding.quantity)} held`,
        held: holding.quantity,
      })),
  )
  const choice = choices.find((item) => `${item.accountId}|${item.key}` === picked) ?? null

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!choice) return
    preview.mutate({
      account_id: choice.accountId,
      target: choice.key,
      quantity: quantity.trim() || choice.held,
      sale_date: saleDate || null,
      price: price.trim() || null,
    })
  }

  return (
    <Card title="Sell preview" description="FIFO lots, gain per lot, term and estimated tax for a sale you describe. Another matching method is never the default.">
      {holdings.isPending && <LoadingSkeleton shapes={['form']}>Loading the sell preview holdings.</LoadingSkeleton>}
      {holdings.isError && (
        <p role="alert" className={styles.error}>
          {holdings.error.message}
        </p>
      )}
      {data && choices.length === 0 && (
        <EmptyState icon={Receipt} title="Nothing held">
          Holdings arrive with the daily Groww sync, and their buys come from the Groww trade export uploaded on{' '}
          <Link to="/portfolio" className={styles.link}>Holdings</Link>.
        </EmptyState>
      )}
      {choices.length > 0 && (
        <form className={styles.form} onSubmit={submit} aria-label="Sell preview">
          <label className={styles.field}>
            <span className={styles.label}>Holding</span>
            <NativeSelect
              className={styles.select}
              value={picked}
              onChange={(event) => {
                setPicked(event.target.value)
                setQuantity('')
                preview.reset()
              }}
              required
            >
              <option value="">Choose a holding</option>
              {choices.map((item) => (
                <option key={`${item.accountId}|${item.key}`} value={`${item.accountId}|${item.key}`}>
                  {item.label}
                </option>
              ))}
            </NativeSelect>
          </label>
          <div className={styles.row}>
            <label className={`${styles.field} ${styles.grow}`}>
              <span className={styles.label}>Quantity</span>
              <Input className={styles.input} inputMode="decimal" value={quantity} placeholder={choice ? `All ${formatQuantity(choice.held)}` : ''} onChange={(event) => setQuantity(event.target.value)} />
            </label>
            <label className={`${styles.field} ${styles.grow}`}>
              <span className={styles.label}>Sale date</span>
              <Input className={styles.input} type="date" value={saleDate || (data?.as_of ?? '')} min={data?.as_of} onChange={(event) => setSaleDate(event.target.value)} />
            </label>
            <label className={`${styles.field} ${styles.grow}`}>
              <span className={styles.label}>Price per unit</span>
              <Input className={styles.input} inputMode="decimal" value={price} placeholder="Latest close or NAV" onChange={(event) => setPrice(event.target.value)} />
            </label>
          </div>
          <div className={styles.actions}>
            <Button type="submit" disabled={!choice || preview.isPending}>
              Preview
            </Button>
          </div>
        </form>
      )}
      {preview.isError && (
        <p role="alert" className={styles.error}>
          {preview.error.message}
        </p>
      )}
      {preview.data && <PreviewResult preview={preview.data} show={show} />}
    </Card>
  )
}

function partColumns(show: Open): readonly Column<RealisedPart>[] {
  return [
    {
      id: 'sale',
      header: 'Sale',
      cell: (part) => (
        <div className={styles.stack}>
          <span>
            {part.symbol ?? part.name}, sold {formatIstDate(part.sold_on)}
          </span>
          <span className={styles.codes}>
            {accountName(part.account)} · {part.origin}
          </span>
        </div>
      ),
    },
    { id: 'quantity', header: 'Units', numeric: true, cell: (part) => formatQuantity(part.quantity) },
    {
      id: 'gain',
      header: 'Gain',
      numeric: true,
      cell: (part) => (
        <Figure open={() => show(partCalculation(part, part.symbol ?? part.name))} name={`Gain on ${part.symbol ?? part.name} sold ${formatIstDate(part.sold_on)}, how was this calculated`}>
          <Change kind="inr" value={part.gain} />
        </Figure>
      ),
    },
    { id: 'term', header: 'Term', cell: (part) => <TermBadge term={part.term} /> },
    { id: 'section', header: 'Section', cell: (part) => part.section ?? '–' },
    { id: 'tax', header: 'Tax', cell: (part) => <TaxCell part={part} /> },
  ]
}

const REASONS_SHOWN = 3

function YearReasons({ reasons }: { reasons: readonly string[] }) {
  if (reasons.length === 0) return null
  const more = reasons.length - REASONS_SHOWN
  return (
    <ul aria-label="Why the year cannot be estimated">
      {reasons.slice(0, REASONS_SHOWN).map((reason) => (
        <li key={reason}>Cannot estimate: {reason}</li>
      ))}
      {more > 0 && <li>And {more} more, each in the working.</li>}
    </ul>
  )
}

function RealisedYearSection({ data, show }: { data: Realised; show: Open }) {
  const year = data.year
  const fy = financialYear(data.financial_year)
  const returnFiled = year.rules.find((rule) => rule.code === 'carry_forward.return_filed')
  return (
    <section className={styles.reasons} aria-label="The realised year after set-off">
      <dl className={styles.summary}>
        {data.groups.map((group) => (
          <div key={`${group.tax_asset_class}-${group.term}`}>
            <dt>
              {classLabel(group.tax_asset_class)}, {group.term === null ? 'no term' : group.term === 'long' ? 'long-term' : 'short-term'}
            </dt>
            <dd className="tabular">
              <Change kind="inr" value={group.gain} />
            </dd>
          </div>
        ))}
        <div>
          <dt>Tax for {fy} after set-off</dt>
          <dd>
            <Figure open={() => show(yearTaxCalculation(data))} name="Tax on realised gains after set-off, how was this calculated">
              {year.tax.total === null ? 'Cannot estimate' : formatInr(year.tax.total)}
            </Figure>
          </dd>
        </div>
      </dl>
      {year.tax.total === null && <p className={styles.hint}>{formatInr(year.covered_total)} on the parts that can be estimated.</p>}
      <YearReasons reasons={year.tax.cannot_estimate} />
      {year.profile_note ? (
        <p className={styles.hint}>{year.profile_note}</p>
      ) : (
        <p className={styles.hint}>
          Losses carried in from your profile: {formatInr(year.short_carried_in)} short-term, {formatInr(year.long_carried_in)} long-term.
        </p>
      )}
      <YearTaxLines tax={year.tax} caption={`Gains of ${fy}, after set-off`} stepsLabel="Losses set off this year" />
      {returnFiled && carriesForward(year.tax) && <p className={styles.hint}>{returnFiled.says}</p>}
      {year.profile_items.length > 0 && (
        <p className={styles.hint}>
          Your profile’s gains for the year, {year.profile_items.map((item) => `${item.what} ${formatInr(item.gain, { signed: true })}`).join('; ')}, are taken as realised outside this ledger. A figure typed there for trades
          since imported counts twice.
        </p>
      )}
    </section>
  )
}

function RealisedCard({ show, year, setYear }: { show: Open; year: number | null; setYear: (year: number) => void }) {
  const realised = useRealised(year)
  const data: Realised | undefined = realised.data
  const shown = year ?? data?.financial_year ?? null
  return (
    <Card
      title={shown === null ? 'Realised gains' : `Realised gains, ${financialYear(shown)}`}
      description="From the sells already entered and your profile’s figures for the year, with the year’s tax after set-off as a sell preview works it."
      actions={
        data && (
          <label className={styles.field}>
            <span className={styles.label}>Financial year</span>
            <NativeSelect className={styles.select} value={shown ?? data.financial_year} onChange={(event) => setYear(Number(event.target.value))}>
              {data.years.map((option) => (
                <option key={option} value={option}>
                  {financialYear(option)}
                </option>
              ))}
            </NativeSelect>
          </label>
        )
      }
    >
      {realised.isPending && <LoadingSkeleton shapes={['summary', 'table']}>Loading the realised gains.</LoadingSkeleton>}
      {realised.isError && (
        <p role="alert" className={styles.error}>
          {realised.error.message}
        </p>
      )}
      {data && (
        <>
          <RealisedYearSection data={data} show={show} />
          {data.parts.length === 0 ? (
            <p className={styles.hint}>
              No sell entered from {formatIstDate(data.start)} to {formatIstDate(data.before)}, the day after the year.
            </p>
          ) : (
            <>
              <DataTable caption="Realised parts of lots" columns={partColumns(show)} rows={data.parts} rowKey={(part) => `${part.sale_transaction_id}-${part.origin}`} stacked />
              <a href={realisedCsvUrl(data.financial_year)} download className={styles.link}>
                Download the parts as CSV
              </a>
            </>
          )}
        </>
      )}
    </Card>
  )
}

export function TaxDeskScreen() {
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  const [year, setYear] = useState<number | null>(null)
  return (
    <Page>
      <PageHeader title="Tax" description="What a sale would cost in tax before you place it yourself, and the gains you have realised this year. Every figure opens its working." />
      <p role="note" className={desk.disclaimer}>
        {DISCLAIMER}
      </p>
      <PreviewCard show={setCalculation} />
      <RealisedCard show={setCalculation} year={year} setYear={setYear} />
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
    </Page>
  )
}
