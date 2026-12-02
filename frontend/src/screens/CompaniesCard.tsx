import { useId, useState } from 'react'
import { Link } from 'react-router'
import { useSectorCompanies, type SectorCompanies, type SectorCompany, type SetMetric } from '../api/sectors'
import type { SectorSummary } from '../api/universe'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { NativeSelect } from '../components/ui/native-select'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import { formatExact, formatIstDateTime, formatPercent, formatPoints, formatRatio, formatZ } from '../lib/format'
import styles from './CompaniesCard.module.css'

function formatValue(metric: SetMetric, raw: string | null): string {
  switch (metric.unit) {
    case 'percent':
      return formatPercent(raw)
    case 'percentage_points':
      return formatPoints(raw)
    case 'ratio':
      return formatRatio(raw, 2)
    case null:
      return '–'
    default: {
      const unknown: never = metric.unit
      return unknown
    }
  }
}

function header(metric: SetMetric): string {
  return `${metric.label}${metric.unit === 'ratio' ? ' (×)' : ''}${metric.stand_in ? ' *' : ''}`
}

function noZ(metric: SetMetric): string | null {
  switch (metric.z_status) {
    case 'too_few':
      return `${metric.with_value} companies have a value, and a Z needs 5.`
    case 'no_spread':
      return 'Every company with a value has the same one.'
    default:
      return null
  }
}

function MetricCell({ metric, company }: { metric: SetMetric; company: SectorCompany }) {
  const score = company.metrics[metric.id]
  if (!score || score.raw === null) {
    return (
      <span title={score?.reason ?? undefined}>
        –<span className="sr-only">{score?.reason ? `, ${score.reason}` : ''}</span>
      </span>
    )
  }
  return (
    <span className={styles.value} title={score.note ?? undefined}>
      {formatValue(metric, score.raw)}
      <span className={styles.z}>{score.z === null ? 'No Z' : `Z ${formatZ(score.z)}`}</span>
      {score.note && (
        <span className={styles.z}>
          Adjusted<span className="sr-only">, {score.note}</span>
        </span>
      )}
    </span>
  )
}

function adjustments(found: SectorCompanies): string[] {
  return found.companies.flatMap((company) => {
    const notes = new Set(Object.values(company.metrics).flatMap((score) => (score.note ? [score.note] : [])))
    return [...notes].map((note) => `${company.symbol ?? company.name}: ${note}.`)
  })
}

function CompaniesTable({ found }: { found: SectorCompanies }) {
  const tierA = found.metrics.filter((metric) => metric.tier === 'A')
  const tierB = found.metrics.filter((metric) => metric.tier === 'B')
  const adjusted = adjustments(found)
  const columns: readonly Column<SectorCompany>[] = [
    { id: 'rank', header: 'Rank', numeric: true, cell: (company) => company.rank ?? '–' },
    {
      id: 'company',
      header: 'Company',
      cell: (company) => (
        <span className={styles.company}>
          <Link to={`/dossier/${company.isin}`}>{company.name}</Link>
          <span className={styles.codes}>{company.symbol ?? 'No symbol'}</span>
        </span>
      ),
    },
    {
      id: 'composite',
      header: 'Composite',
      numeric: true,
      cell: (company) => (
        <span className={styles.composite}>
          {formatZ(company.composite)}
          {company.partial && <StatusBadge status="warning" label="Partial" />}
        </span>
      ),
    },
    ...tierA.map((metric) => ({
      id: metric.id,
      header: header(metric),
      numeric: true,
      cell: (company: SectorCompany) => <MetricCell metric={metric} company={company} />,
    })),
  ]
  return (
    <>
      <p className={styles.hint}>
        Metric set {found.set_file}, from the statements known at {formatIstDateTime(found.as_of)}.
      </p>
      <DataTable
        caption={`Ranked companies in ${found.sector_name}`}
        columns={columns}
        rows={found.companies}
        rowKey={(company) => company.symbol ?? company.name}
        empty={<p className={styles.hint}>No Nifty 500 member is in this sector.</p>}
      />
      {adjusted.length > 0 && (
        <div className={styles.hint}>
          EPS put on the share basis of the newest year, so EPS growth and share dilution compare like with like:
          <ul className={styles.adjusted} aria-label="EPS adjusted for bonuses and splits">
            {adjusted.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      <ul className={styles.metrics} aria-label="Metrics in this set">
        {tierA.map((metric) => (
          <li key={metric.id}>
            <span className={styles.metricName}>
              {metric.label}
              {metric.stand_in && <StatusBadge status="estimated" label="Stand-in" />}
            </span>
            <span>
              Weight {formatExact(metric.weight)}, {metric.direction === 'lower' ? 'lower' : 'higher'} is better,{' '}
              {metric.with_value} of {found.companies.length} companies with a value. Computed as {metric.formula}.
              {metric.stand_in && ` Stands in for ${metric.stand_in}.`}
              {noZ(metric) && ` No Z: ${noZ(metric)}`}
            </span>
          </li>
        ))}
      </ul>
      {tierB.length > 0 && (
        <p className={styles.hint}>
          Not available yet, since they need document extraction: {tierB.map((metric) => metric.label).join(', ')}.
        </p>
      )}
    </>
  )
}

export function CompaniesCard({ sectors }: { sectors: readonly SectorSummary[] }) {
  const [code, setCode] = useState<string | null>(null)
  const pickerId = useId()
  const companies = useSectorCompanies(code)
  const name = sectors.find((sector) => sector.code === code)?.name
  return (
    <Card
      title={name ? `Companies in ${name}` : 'Companies within a sector'}
      description="A sector's Nifty 500 members compared only with each other, on the sector's own metric set: a robust Z-score per metric across the sector, clipped at ±3 and signed so higher is better, and the weighted composite. Computed from the statements known now. A metric marked * stands in for the usual measure, because Upstox does not send the lines it needs."
    >
      <div className={styles.field}>
        <label htmlFor={pickerId}>Compare the companies in</label>
        <NativeSelect id={pickerId} value={code ?? ''} onChange={(event) => setCode(event.target.value || null)}>
          <option value="">Choose a sector</option>
          {sectors.map((sector) => (
            <option key={sector.code} value={sector.code}>
              {sector.name}
            </option>
          ))}
        </NativeSelect>
      </div>
      {companies.isLoading && <LoadingSkeleton shapes={['table']}>Loading the companies.</LoadingSkeleton>}
      {companies.isError && (
        <p role="alert" className={styles.error}>
          {companies.error.message}
        </p>
      )}
      {companies.data && <CompaniesTable found={companies.data} />}
    </Card>
  )
}
