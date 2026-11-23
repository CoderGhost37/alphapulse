import type { Calculation } from '../components/CalculationDrawer'
import { DataTable, type Column } from '../components/DataTable'
import type { ChargeLine, YearTax, YearView } from '../api/taxDesk'
import { formatInr, formatIstDate, signOfDecimal } from '../lib/format'
import styles from './Ledger.module.css'
import { Figure } from './TaxFigure'
import { chargeLabel, isNegative, saleTaxCalculation, stepText, unsigned } from './taxYear'
import { financialYear } from './taxLabels'

type Open = (calculation: Calculation) => void

function chargeColumns(): readonly Column<ChargeLine>[] {
  return [
    {
      id: 'charge',
      header: 'Gains taxed as',
      cell: (line) => (
        <div className={styles.company}>
          <span>{chargeLabel(line.charge)}</span>
          <span className={styles.codes}>Section {line.charge.section}</span>
        </div>
      ),
    },
    { id: 'gains', header: 'Gains', numeric: true, cell: (line) => formatInr(line.gains) },
    { id: 'netted', header: 'Own losses netted', numeric: true, cell: (line) => formatInr(line.netted) },
    { id: 'set_off', header: 'Other losses set off', numeric: true, cell: (line) => formatInr(line.set_off) },
    { id: 'exempt', header: 'Exempt', numeric: true, cell: (line) => (line.charge.exemption === null ? '–' : formatInr(line.exemption_used)) },
    { id: 'taxable', header: 'Taxable', numeric: true, cell: (line) => formatInr(line.taxable) },
    { id: 'tax', header: 'Tax', numeric: true, cell: (line) => formatInr(line.tax) },
  ]
}

function carryText(year: YearView): string | null {
  const adds = [
    { value: year.short_carry_added, term: 'short-term' },
    { value: year.long_carry_added, term: 'long-term' },
  ].filter(({ value }) => signOfDecimal(value, 4) === 'up')
  if (adds.length === 0) return null
  return `It adds ${adds.map(({ value, term }) => `${formatInr(value)} of ${term} loss`).join(' and ')} to the losses carried forward.`
}

function effectText(year: YearView): string {
  if (year.sale_tax === null) return 'The year’s tax cannot be estimated, so neither can what this sale changes.'
  if (isNegative(year.sale_tax)) return `This sale’s tax is ${formatInr('0')}. Its loss lowers the year’s tax by ${formatInr(unsigned(year.sale_tax))}.`
  if (signOfDecimal(year.sale_tax, 4) === 'flat') return `This sale’s tax is ${formatInr('0')}.`
  return `This sale adds ${formatInr(year.sale_tax)} to the year’s tax.`
}

/** A year's set-off steps, its gains by charge and what it carries forward. */
export function YearTaxLines({ tax, caption, stepsLabel }: { tax: YearTax; caption: string; stepsLabel: string }) {
  const forward = [
    { value: tax.short_carried_forward, term: 'short-term' },
    { value: tax.long_carried_forward, term: 'long-term' },
  ].filter(({ value }) => signOfDecimal(value, 4) === 'up')
  return (
    <>
      {tax.steps.length > 0 ? (
        <ol aria-label={stepsLabel}>
          {tax.steps.map((step) => (
            <li key={`${step.loss}-${step.against.section}-${step.against.rate_percent}-${step.against.term}`}>{stepText(step)}.</li>
          ))}
        </ol>
      ) : (
        <p className={styles.hint}>No loss is set off this year.</p>
      )}
      <DataTable
        caption={caption}
        columns={chargeColumns()}
        rows={tax.charges}
        rowKey={(line) => `${line.charge.term}-${line.charge.rate_from}-${line.charge.rate_percent}-${line.charge.section}`}
        stacked
        empty={<p className={styles.hint}>No gain is left to tax this year.</p>}
      />
      <p className={styles.hint}>
        {forward.length === 0
          ? 'Nothing is carried forward.'
          : `Carried forward: ${forward.map(({ value, term }) => `${formatInr(value)} ${term}`).join(', ')}, for up to eight tax years.`}
      </p>
    </>
  )
}

export function YearSection({ year, name, profileAsOf, show }: { year: YearView; name: string; profileAsOf: string; show: Open }) {
  const fy = financialYear(year.financial_year)
  const withSale = year.with_sale
  const carry = carryText(year)
  return (
    <section className={styles.reasons} aria-label="The year after set-off">
      <h3 className={styles.subhead}>{fy} after set-off</h3>
      <p>
        <Figure open={() => show(saleTaxCalculation(year, name, profileAsOf))} name="The year after set-off, how was this calculated" inline>
          {effectText(year)}
        </Figure>{' '}
        {carry}
      </p>
      {year.cannot_estimate.length > 0 && (
        <ul>
          {year.cannot_estimate.map((reason) => (
            <li key={reason}>Cannot estimate: {reason}</li>
          ))}
        </ul>
      )}
      {year.profile_note && <p className={styles.hint}>{year.profile_note}</p>}
      <YearTaxLines tax={withSale} caption={`Gains of ${fy}, with the sale`} stepsLabel="Losses set off, with the sale" />
      <p className={styles.hint}>
        Year’s tax with the sale {withSale.total === null ? 'cannot be estimated' : formatInr(withSale.total)}, without it{' '}
        {year.without_sale.total === null ? 'cannot be estimated' : formatInr(year.without_sale.total)}.
      </p>
      <p className={styles.hint}>
        Gains and losses of the year: {year.items.map((item) => `${item.what} ${formatInr(item.gain, { signed: true })}`).join('; ') || 'none'}. Set-off rules read on{' '}
        {formatIstDate(year.rules[0]?.verified_on ?? null)}; each, with its passages, is in the working.
      </p>
    </section>
  )
}
