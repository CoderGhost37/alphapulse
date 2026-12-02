import { useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useEffect } from 'react'
import {
  type Connection,
  type Job,
  isLive,
  useConnections,
  useJobs,
  useRequestRun,
} from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { StatusBadge } from '../components/StatusBadge'
import { formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './ConnectionsCard.module.css'
import { PROVIDERS, RUN_LABEL, STATES, TODO } from './connectionLabels'

function daysLeft(days: number | null): string {
  if (days === null) return '–'
  if (days === 0) return 'Expiry day'
  const count = formatQuantity(String(Math.abs(days)))
  const unit = Math.abs(days) === 1 ? 'day' : 'days'
  return days > 0 ? `${count} ${unit}` : `${count} ${unit} ago`
}

function RunButton({ connection, job }: { connection: Connection; job: Job | undefined }) {
  const request = useRequestRun(connection.check_job)
  const { button, noun } = RUN_LABEL[connection.provider]
  const waiting = job?.pending_run_id != null
  const running = job?.last_run?.status === 'running'
  return (
    <div className={styles.run}>
      <Button disabled={waiting || running || request.isPending} onClick={() => request.mutate()}>
        <Play size={14} aria-hidden />
        {request.isPending ? 'Requesting…' : button}
      </Button>
      {(waiting || running) && (
        <p role="status" className={styles.note}>
          {running ? `The ${noun} is running.` : `The ${noun} is waiting for the worker.`}
        </p>
      )}
      {request.isError && (
        <p role="alert" className={styles.alert}>
          {request.error.message}
        </p>
      )}
    </div>
  )
}

function ConnectionBlock({ connection, job }: { connection: Connection; job: Job | undefined }) {
  const { status, label } = STATES[connection.state]
  const name = PROVIDERS[connection.provider]
  const todo = TODO[connection.provider][connection.state]
  const groww = connection.provider === 'groww'
  return (
    <section className={styles.connection} aria-label={name}>
      <div className={styles.head}>
        <h3 className={styles.name}>{name}</h3>
        <StatusBadge status={status} label={label} />
      </div>
      {connection.checked_at !== null && (
        <dl className={styles.figures}>
          {groww ? (
            <>
              <div>
                <dt>Last sync</dt>
                <dd>{connection.synced_at ? formatIstDateTime(connection.synced_at) : 'None yet'}</dd>
              </div>
              <div>
                <dt>Holdings read</dt>
                <dd className="tabular">{connection.holdings === null ? '–' : formatQuantity(String(connection.holdings))}</dd>
              </div>
              <div>
                <dt>Token expires</dt>
                <dd>{connection.expires_at ? formatIstDateTime(connection.expires_at) : '–'}</dd>
              </div>
            </>
          ) : (
            <>
              <div>
                <dt>Expires</dt>
                <dd>{connection.expires_at ? formatIstDate(connection.expires_at) : '–'}</dd>
              </div>
              <div>
                <dt>Days left</dt>
                <dd className="tabular">{daysLeft(connection.days_left)}</dd>
              </div>
            </>
          )}
          <div>
            <dt>Last {groww ? 'login' : 'check'}</dt>
            <dd>{formatIstDateTime(connection.checked_at)}</dd>
          </div>
          <div>
            <dt>{name} answered</dt>
            <dd className="tabular">{connection.http_status === null ? 'No request' : `HTTP ${connection.http_status}`}</dd>
          </div>
        </dl>
      )}
      {connection.detail && <p className={styles.detail}>{connection.detail}</p>}
      {todo && <p className={status === 'error' ? styles.alert : styles.todo}>{todo}</p>}
      <RunButton connection={connection} job={job} />
    </section>
  )
}

/** Broker logins: the Upstox token's daily check and the Groww holdings sync. */
export function ConnectionsCard() {
  const jobs = useJobs()
  const queryClient = useQueryClient()
  const watched = jobs.data?.filter((job) => job.name === 'upstox_token_check' || job.name === 'groww_holdings') ?? []
  const live = watched.some((job) => job.pending_run_id !== null || (job.last_run !== null && isLive(job.last_run.status)))
  const connections = useConnections(live)
  const finished = watched.map((job) => job.last_run?.finished_at ?? '').join(' ')

  // A run commits its result just before it finishes, so a newly finished run means a new reading.
  useEffect(() => {
    if (finished.trim() !== '') void queryClient.invalidateQueries({ queryKey: ['connections'] })
  }, [finished, queryClient])

  return (
    <Card
      title="Connections"
      description="Broker logins the worker holds. The Upstox token is checked daily at 07:00 IST with one market status read. Groww is logged in at 08:50 and 16:30 IST on trading days to read the demat's holdings, and is sent nothing else."
    >
      {connections.isPending && <LoadingSkeleton shapes={['list']}>Loading the connections.</LoadingSkeleton>}
      {connections.isError && (
        <p role="alert" className={styles.alert}>
          {connections.error.message}
        </p>
      )}
      {connections.data && (
        <div className={styles.list}>
          {connections.data.map((connection) => (
            <ConnectionBlock
              key={connection.provider}
              connection={connection}
              job={jobs.data?.find((job) => job.name === connection.check_job)}
            />
          ))}
        </div>
      )}
      <p className={styles.muted}>
        The Upstox token and the Groww key and secret stay in files only the worker reads, never in this app. Replace a file on the server; see PROGRESS.
        Groww&apos;s access token is made for each sync and never stored.
      </p>
    </Card>
  )
}
