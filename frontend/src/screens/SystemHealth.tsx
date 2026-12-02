import { RefreshCw } from 'lucide-react'
import { HEALTH_REFRESH_MS, useHealth, type HealthReading } from '../api/health'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { type Calculation, HowCalculated } from '../components/CalculationDrawer'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatIstTime } from '../lib/format'
import styles from './SystemHealth.module.css'

interface Row {
  component: string
  status: Status
  label?: string
  detail: string
}

function rowsFor(reading: HealthReading | undefined, unreachable: boolean): Row[] {
  if (unreachable) {
    return [
      { component: 'API', status: 'error', label: 'Unreachable', detail: 'GET /healthz got no health reading.' },
      { component: 'Database', status: 'stale', label: 'Unknown', detail: 'Only the API can check it, and the API is not answering.' },
    ]
  }
  if (!reading) return []
  const { health } = reading
  return [
    {
      component: 'API',
      status: health.status === 'ok' ? 'ok' : 'warning',
      label: health.status === 'ok' ? undefined : 'Degraded',
      detail: `GET /healthz answered HTTP ${reading.httpStatus}.`,
    },
    {
      component: 'Database',
      status: health.database === 'ok' ? 'ok' : 'error',
      detail:
        health.database === 'ok'
          ? 'The API ran a test query and it returned.'
          : 'The API could not run a test query. Its log has the reason.',
    },
  ]
}

const COLUMNS: readonly Column<Row>[] = [
  { id: 'component', header: 'Component', cell: (row) => row.component },
  { id: 'status', header: 'Status', cell: (row) => <StatusBadge status={row.status} label={row.label} /> },
  { id: 'detail', header: 'Detail', cell: (row) => <span className={styles.detail}>{row.detail}</span> },
]

function calculationFor(reading: HealthReading, checkedAt: number): Calculation {
  const asOf = new Date(checkedAt).toISOString()
  return {
    title: 'API and database status',
    result: { label: 'Overall status', value: reading.health.status },
    formula: 'status = "ok" when the database check passes, otherwise "degraded"',
    inputs: [
      { name: 'HTTP status', value: String(reading.httpStatus), source: 'GET /healthz', asOf },
      { name: 'database', value: reading.health.database, source: 'GET /healthz', asOf },
    ],
    steps: [
      { description: 'The browser asks the API for /healthz.', result: `HTTP ${reading.httpStatus}` },
      { description: 'The API runs a test query against Postgres.', result: `database = ${reading.health.database}` },
      { description: 'The API reports its status from that check.', result: `status = ${reading.health.status}` },
    ],
  }
}

export function SystemHealth() {
  const query = useHealth()
  const { data, error, isPending, isFetching, dataUpdatedAt, refetch } = query
  const unreachable = error !== null
  const rows = rowsFor(data, unreachable)

  return (
    <Card
      title="API and database"
      description={`Live from GET /healthz, checked every ${HEALTH_REFRESH_MS / 1000} seconds.`}
      actions={
        <>
          {data && !unreachable && <HowCalculated calculation={calculationFor(data, dataUpdatedAt)} />}
          <Button onClick={() => void refetch()} disabled={isFetching}>
            <RefreshCw size={14} aria-hidden className={isFetching ? styles.spin : undefined} />
            Check now
          </Button>
        </>
      }
    >
      {isPending && (
        <LoadingSkeleton shapes={['table']}>Checking the API.</LoadingSkeleton>
      )}

      {unreachable && (
        <div role="alert" className={styles.alert}>
          <p className={styles.alertTitle}>{error.message}</p>
          <p className={styles.note}>
            {data
              ? `The last good reading was at ${formatIstTime(dataUpdatedAt)}. It is not shown as current.`
              : 'No reading has succeeded since this page loaded.'}
          </p>
        </div>
      )}

      {!isPending && <DataTable caption="API and database status" columns={COLUMNS} rows={rows} rowKey={(row) => row.component} />}

      {data && !unreachable && (
        <p className={styles.note}>Checked at {formatIstTime(dataUpdatedAt)}.</p>
      )}
    </Card>
  )
}
