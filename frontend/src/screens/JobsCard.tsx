import { CalendarClock, Play } from 'lucide-react'
import { useState } from 'react'
import { type Job, type JobRun, type RunStatus, useJobRuns, useJobs, useRequestRun } from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Sheet } from '../components/Sheet'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatDuration, formatIstDateTime, formatQuantity } from '../lib/format'
import { describeSchedule } from './jobSchedule'
import styles from './SystemCards.module.css'

const RUN_STATUS: Record<RunStatus, { status: Status; label: string }> = {
  pending: { status: 'estimated', label: 'Waiting' },
  running: { status: 'estimated', label: 'Running' },
  succeeded: { status: 'ok', label: 'Succeeded' },
  failed: { status: 'error', label: 'Failed' },
  skipped: { status: 'warning', label: 'Skipped' },
}

const TRIGGERS: Record<JobRun['trigger'], string> = {
  scheduled: 'Scheduled',
  retry: 'Retry',
  manual: 'Manual',
}

function RunBadge({ run }: { run: JobRun }) {
  const { status, label } = RUN_STATUS[run.status]
  return <StatusBadge status={status} label={label} />
}

function rows(value: number | null): string {
  return value === null ? '–' : formatQuantity(String(value))
}

/** The latest run's status, times and error, and the last success when that run did not succeed. */
function LastRun({ job }: { job: Job }) {
  const run = job.last_run
  return (
    <span className={styles.stack}>
      <span className={styles.runHead}>
        {run ? <RunBadge run={run} /> : <StatusBadge status="stale" label="Never run" />}
        {job.pending_run_id !== null && <StatusBadge status="estimated" label="Run requested" />}
      </span>
      {run?.started_at && <span className={`${styles.muted} ${styles.nowrap}`}>Started {formatIstDateTime(run.started_at)}</span>}
      {run?.finished_at && <span className={`${styles.muted} ${styles.nowrap}`}>Finished {formatIstDateTime(run.finished_at)}</span>}
      {run?.error && (
        <span className={styles.cellError} title={run.error}>
          {run.error}
        </span>
      )}
      {run && run.status !== 'succeeded' && (
        <span className={`${styles.muted} ${styles.nowrap}`}>
          Last success {job.last_succeeded_at ? formatIstDateTime(job.last_succeeded_at) : 'never'}
        </span>
      )}
    </span>
  )
}

function schedule(job: Job): string {
  return job.trading_days_only ? `${describeSchedule(job.schedule)}, trading days only` : describeSchedule(job.schedule)
}

export function JobsCard() {
  const jobs = useJobs()
  const [openName, setOpenName] = useState<string | null>(null)
  const open = jobs.data?.find((job) => job.name === openName) ?? null
  const failed = jobs.data?.filter((job) => job.last_run?.status === 'failed') ?? []
  const neverRun = jobs.data?.filter((job) => job.last_run === null).length ?? 0

  const columns: readonly Column<Job>[] = [
    {
      id: 'job',
      header: 'Job',
      cell: (job) => (
        <span className={styles.stack}>
          <button type="button" className={styles.linkButton} onClick={() => setOpenName(job.name)}>
            {job.name}
          </button>
          <span className={`${styles.jobText} ${styles.muted}`}>{job.description}</span>
        </span>
      ),
    },
    {
      id: 'schedule',
      header: 'Schedule',
      cell: (job) => (
        <span className={styles.stack}>
          <span className={styles.scheduleText}>{schedule(job)}</span>
          <span className={`${styles.muted} ${styles.nowrap}`}>Next {formatIstDateTime(job.next_run_at)}</span>
        </span>
      ),
    },
    { id: 'last', header: 'Last run', cell: (job) => <LastRun job={job} /> },
    { id: 'duration', header: 'Took', numeric: true, cell: (job) => formatDuration(job.last_run?.duration_seconds) },
    { id: 'rows', header: 'Rows changed', numeric: true, cell: (job) => rows(job.last_run?.rows_changed ?? null) },
  ]

  return (
    <Card
      title="Jobs"
      description="Every scheduled job in the registry, with its latest run that is not waiting for the worker. Open a job for its run history or to run it now."
    >
      {jobs.isPending && <LoadingSkeleton shapes={['table']}>Loading the jobs.</LoadingSkeleton>}
      {jobs.isError && (
        <p role="alert" className={styles.alert}>
          {jobs.error.message}
        </p>
      )}
      {jobs.data && jobs.data.length === 0 && <EmptyState compact icon={CalendarClock} title="No jobs are registered" />}
      {jobs.data && jobs.data.length > 0 && (
        <>
          <p className={failed.length > 0 ? styles.alert : styles.note}>
            {failed.length > 0
              ? `${failed.length} of ${jobs.data.length} jobs failed on their last run: ${failed.map((job) => job.name).join(', ')}.`
              : `No job failed on its last run.`}
            {neverRun > 0 && ` ${neverRun} ${neverRun === 1 ? 'job has' : 'jobs have'} never run.`}
          </p>
          <DataTable caption="Scheduled jobs" columns={columns} rows={jobs.data} rowKey={(job) => job.name} />
        </>
      )}
      <Sheet open={open !== null} onClose={() => setOpenName(null)} title={open ? `Job ${open.name}` : 'Job'}>
        {open && <JobDetail job={open} />}
      </Sheet>
    </Card>
  )
}

function JobDetail({ job }: { job: Job }) {
  const request = useRequestRun(job.name)
  const history = useJobRuns(job.name)
  const runs = history.data?.pages.flatMap((page) => page.runs) ?? []
  const waiting = job.pending_run_id !== null

  return (
    <>
      <p className={styles.note}>{job.description}</p>
      <dl className={`${styles.details} ${styles.section}`}>
        <div>
          <dt>Schedule</dt>
          <dd>{schedule(job)}</dd>
          <dd className={styles.muted}>
            Crontab <code className={styles.mono}>{job.schedule}</code>, read in IST
          </dd>
        </div>
        <div>
          <dt>Catch-up</dt>
          <dd>
            {job.catch_up_seconds === null
              ? 'A missed slot is not run later.'
              : `A missed slot runs when the worker starts within ${formatDuration(job.catch_up_seconds)} of it.`}
          </dd>
        </div>
        <div>
          <dt>Next run</dt>
          <dd>{formatIstDateTime(job.next_run_at)}</dd>
        </div>
        <div>
          <dt>Last success</dt>
          <dd>{job.last_succeeded_at ? formatIstDateTime(job.last_succeeded_at) : 'Never'}</dd>
        </div>
      </dl>

      <div className={styles.section}>
        <div className={styles.more}>
          <Button variant="primary" disabled={waiting || request.isPending} onClick={() => request.mutate()}>
            <Play size={14} aria-hidden />
            {request.isPending ? 'Requesting…' : 'Run now'}
          </Button>
          {waiting && (
            <p role="status" className={styles.note}>
              Run #{job.pending_run_id} is waiting for the worker.
            </p>
          )}
        </div>
        {request.isError && (
          <p role="alert" className={styles.alert}>
            {request.error.message}
          </p>
        )}
        <p className={styles.muted}>The worker runs it within a few seconds while it is up. Nothing runs in this page.</p>
      </div>

      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Run history</h3>
        {history.isPending && <LoadingSkeleton shapes={['table']}>Loading the runs.</LoadingSkeleton>}
        {history.isError && (
          <p role="alert" className={styles.alert}>
            {history.error.message}
          </p>
        )}
        {history.data && runs.length === 0 && <p className={styles.note}>This job has never run.</p>}
        {runs.length > 0 && (
          <ol className={styles.runs} aria-label={`Runs of ${job.name}`}>
            {runs.map((run) => (
              <li key={run.id} className={styles.run}>
                <span className={styles.runHead}>
                  <span className="tabular">#{run.id}</span>
                  <span className={styles.muted}>{TRIGGERS[run.trigger]}</span>
                  <RunBadge run={run} />
                </span>
                <span className={styles.note}>
                  {run.started_at
                    ? `Started ${formatIstDateTime(run.started_at)}`
                    : `Requested ${formatIstDateTime(run.requested_at)}`}
                  {run.duration_seconds !== null && `, took ${formatDuration(run.duration_seconds)}`}
                  {run.rows_changed !== null && `, ${rows(run.rows_changed)} rows changed`}
                </span>
                {run.error && <span className={styles.runError}>{run.error}</span>}
              </li>
            ))}
          </ol>
        )}
        {history.hasNextPage && (
          <Button onClick={() => void history.fetchNextPage()} disabled={history.isFetchingNextPage}>
            {history.isFetchingNextPage ? 'Loading…' : 'Show older runs'}
          </Button>
        )}
      </div>
    </>
  )
}
