import { useId } from 'react'
import { Link } from 'react-router'
import type { SourceDocument } from '../api/documents'
import {
  isLive,
  useExtractionRuns,
  useRequestExtraction,
  useSetSending,
  useSpend,
  type ExtractionRun,
} from '../api/extraction'
import { Button } from '../components/Button'
import { formatIstDateTime, formatUsd } from '../lib/format'
import styles from './ExtractionPanel.module.css'

const OUTCOME: Record<NonNullable<ExtractionRun['outcome']>, string> = {
  proposals: 'Themes proposed',
  empty: 'No themes proposed',
  api_error: 'OpenAI answered with an error',
  incomplete: 'The answer was cut short',
  refusal: 'OpenAI refused',
  malformed: 'The answer could not be read',
  schema_invalid: 'The answer broke the schema',
  over_cap: 'Not sent: over the monthly cap',
  not_sendable: 'Not sent: no longer marked as public',
  too_long: 'Not sent: the document is too long',
  no_answer: 'Sent, but no answer arrived',
}

function runStatus(run: ExtractionRun): string {
  switch (run.status) {
    case 'queued':
      return 'Waiting for the worker'
    case 'sending':
      return 'With OpenAI'
    case 'done':
    case 'failed':
      return run.outcome === null ? run.status : OUTCOME[run.outcome]
    default: {
      const unknown: never = run.status
      return unknown
    }
  }
}

function runCost(run: ExtractionRun): string {
  if (run.cost_usd !== null) return formatUsd(run.cost_usd)
  if (run.reserved_usd !== null) return `up to ${formatUsd(run.reserved_usd)} (no usage came back)`
  return 'Nothing spent'
}

/** Marking a public document for OpenAI, asking for themes, and what each attempt did. */
export function ExtractionPanel({ document }: { document: SourceDocument }) {
  const sending = useSetSending(document.id)
  const request = useRequestExtraction(document.id)
  const runs = useExtractionRuns(document.id)
  const spend = useSpend()
  const id = useId()
  const live = runs.data?.some(isLive) ?? false
  const done = runs.data?.some((run) => run.status === 'done' && run.current) ?? false

  return (
    <section className={styles.panel} aria-labelledby={`${id}-heading`}>
      <h3 id={`${id}-heading`} className={styles.heading}>
        Themes from OpenAI
      </h3>
      <label className={styles.check}>
        <input
          type="checkbox"
          checked={document.may_send}
          disabled={sending.isPending}
          aria-describedby={`${id}-mark`}
          onChange={(event) => sending.mutate(event.target.checked)}
        />
        <span>Public document: its page text may be sent to OpenAI</span>
      </label>
      <p id={`${id}-mark`} className={styles.hint}>
        Mark only official and public documents, such as IMF, World Bank, RBI or Government of India releases. Never
        mark a broker report or anything confidential. Nothing is sent until you ask for themes.
      </p>
      {sending.isError && (
        <p role="alert" className={styles.error}>
          {sending.error.message}
        </p>
      )}
      <div className={styles.actions}>
        <Button
          variant="primary"
          disabled={!document.may_send || request.isPending || live || done}
          onClick={() => request.mutate()}
        >
          {request.isPending ? 'Queueing…' : 'Propose themes'}
        </Button>
        {spend.data && (
          <span className={styles.hint}>
            {formatUsd(spend.data.spent_usd)} of this month&apos;s {formatUsd(spend.data.cap_usd)} cap spent.
          </span>
        )}
      </div>
      {done && (
        <p className={styles.hint}>
          This document was read once already. Its proposals are on the <Link to="/review">Review</Link> screen.
        </p>
      )}
      {request.isError && (
        <p role="alert" className={styles.error}>
          {request.error.message}
        </p>
      )}
      {runs.isError && (
        <p role="alert" className={styles.error}>
          {runs.error.message}
        </p>
      )}
      {runs.data && runs.data.length > 0 && (
        <ul className={styles.runs} aria-label="Extraction runs">
          {runs.data.map((run) => (
            <li key={run.id} className={styles.run}>
              <span className={styles.title}>{runStatus(run)}</span>
              <span className={styles.hint}>
                Asked {formatIstDateTime(run.requested_at)} · {run.model} · {runCost(run)}
              </span>
              {run.detail && <span className={styles.hint}>{run.detail}</span>}
              {run.proposals > 0 && (
                <span>
                  {run.proposals} proposed, {run.awaiting_review} waiting for review.{' '}
                  {run.awaiting_review > 0 && <Link to="/review">Review them</Link>}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
