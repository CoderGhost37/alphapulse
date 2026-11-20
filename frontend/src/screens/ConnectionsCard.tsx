import { useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useEffect } from 'react'
import {
  type Connection,
  type ConnectionState,
  type Job,
  isLive,
  useConnections,
  useJobs,
  useRequestRun,
} from '../api/system'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './ConnectionsCard.module.css'

const PROVIDERS: Record<Connection['provider'], string> = {
  upstox: 'Upstox',
  groww: 'Groww',
}

const STATES: Record<ConnectionState, { status: Status; label: string }> = {
  ok: { status: 'ok', label: 'Working' },
  expiring: { status: 'warning', label: 'Expiring soon' },
  expired: { status: 'error', label: 'Expired' },
  rejected: { status: 'error', label: 'Refused' },
  missing: { status: 'error', label: 'No token file' },
  unreadable: { status: 'error', label: 'Unreadable' },
  unconfirmed: { status: 'warning', label: 'Not confirmed' },
  never_checked: { status: 'stale', label: 'Never checked' },
  not_built: { status: 'estimated', label: 'Not built' },
}

const NEW_TOKEN =
  'Generate a new Analytics Token on the Upstox developer page, replace the token file on the server, then run the check.'

const UPSTOX_TODO: Partial<Record<ConnectionState, string>> = {
  expiring: NEW_TOKEN,
  expired: NEW_TOKEN,
  rejected: `Upstox refused the token, so it was likely replaced by a newer one or revoked. ${NEW_TOKEN}`,
  missing: 'Put the Analytics Token in the file UPSTOX_ANALYTICS_TOKEN_FILE names on the server, then run the check.',
  unreadable: 'The file does not hold an Analytics Token as Upstox issues it. Replace the token file on the server, then run the check.',
  unconfirmed: 'Upstox did not say whether the token works. The check runs again at 07:00 IST, or run it now.',
  never_checked: "Run the check to read the token's expiry and confirm that Upstox accepts it.",
}

function daysLeft(days: number | null): string {
  if (days === null) return '–'
  if (days === 0) return 'Expiry day'
  const count = formatQuantity(String(Math.abs(days)))
  const unit = Math.abs(days) === 1 ? 'day' : 'days'
  return days > 0 ? `${count} ${unit}` : `${count} ${unit} ago`
}

function CheckButton({ name, job }: { name: string; job: Job | undefined }) {
  const request = useRequestRun(name)
  const waiting = job?.pending_run_id != null
  const running = job?.last_run?.status === 'running'
  return (
    <div className={styles.run}>
      <Button disabled={waiting || running || request.isPending} onClick={() => request.mutate()}>
        <Play size={14} aria-hidden />
        {request.isPending ? 'Requesting…' : 'Run check now'}
      </Button>
      {(waiting || running) && (
        <p role="status" className={styles.note}>
          {running ? 'The check is running.' : 'The check is waiting for the worker.'}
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
  const todo = connection.provider === 'upstox' ? UPSTOX_TODO[connection.state] : undefined
  const checked = connection.checked_at !== null
  return (
    <section className={styles.connection} aria-label={name}>
      <div className={styles.head}>
        <h3 className={styles.name}>{name}</h3>
        <StatusBadge status={status} label={label} />
      </div>
      {connection.state === 'not_built' ? (
        <p className={styles.note}>Waits for {connection.waits_for}</p>
      ) : (
        <>
          {checked && (
            <dl className={styles.figures}>
              <div>
                <dt>Expires</dt>
                <dd>{connection.expires_at ? formatIstDate(connection.expires_at) : '–'}</dd>
              </div>
              <div>
                <dt>Days left</dt>
                <dd className="tabular">{daysLeft(connection.days_left)}</dd>
              </div>
              <div>
                <dt>Last check</dt>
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
          {connection.check_job && <CheckButton name={connection.check_job} job={job} />}
        </>
      )}
    </section>
  )
}

/** Broker logins: the Upstox token's latest daily check, and Groww until it is built. */
export function ConnectionsCard() {
  const jobs = useJobs()
  const queryClient = useQueryClient()
  const check = jobs.data?.find((job) => job.name === 'upstox_token_check')
  const live = check !== undefined && (check.pending_run_id !== null || (check.last_run !== null && isLive(check.last_run.status)))
  const connections = useConnections(live)
  const finished = check?.last_run?.finished_at ?? null

  // A check commits its result just before its run finishes, so a newly finished run means a new reading.
  useEffect(() => {
    if (finished !== null) void queryClient.invalidateQueries({ queryKey: ['connections'] })
  }, [finished, queryClient])

  return (
    <Card
      title="Connections"
      description="Broker logins the worker holds. The Upstox token is checked daily at 07:00 IST with one market status read."
    >
      {connections.isPending && <p className={styles.note}>Loading the connections.</p>}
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
        The token stays in a file only the worker reads, never in this app. Replace the token file on the server; see PROGRESS.
      </p>
    </Card>
  )
}
