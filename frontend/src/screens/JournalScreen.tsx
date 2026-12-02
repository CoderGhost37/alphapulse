import { NotebookPen, Timer } from 'lucide-react'
import { useId, useState } from 'react'
import { Link } from 'react-router'
import {
  useJournal,
  useRunsForward,
  type Journal,
  type JournalBucket,
  type JournalDecision,
  type JournalEntry,
  type JournalHorizon,
  type JournalSummary,
  type RunOutcome,
  type RunsForward,
  type RunSummary,
  type RunWindow,
} from '../api/journal'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatExact, formatInr, formatIstDate, formatIstDateTime, formatPercent, formatZ } from '../lib/format'
import styles from './JournalScreen.module.css'

const DECISIONS: Record<JournalDecision, string> = {
  started: 'Started research',
  candidate: 'Candidate',
  watchlist: 'Watchlist',
  rejected: 'Rejected',
}

const BUCKETS: Record<JournalBucket, { name: string; hint: string }> = {
  picked: { name: 'Candidate or watchlist', hint: 'Each move into candidate or watchlist.' },
  rejected: { name: 'Rejected', hint: 'Each rejection, from the day you rejected it.' },
  undecided: {
    name: 'Researched, undecided',
    hint: 'Started and never moved to candidate, watchlist or rejected.',
  },
}

const THESIS: readonly { key: keyof NonNullable<JournalEntry['thesis']>; label: string }[] = [
  { key: 'why_company', label: 'Why this company' },
  { key: 'why_now', label: 'Why now' },
  { key: 'must_go_right', label: 'What must go right' },
  { key: 'proves_wrong', label: 'What would prove it wrong' },
  { key: 'exit_triggers', label: 'Exit triggers' },
]

type Filter = 'all' | JournalDecision

function monthsText(count: number): string {
  return count === 1 ? '1 month' : `${count} months`
}

function percent(value: string | null) {
  return value === null ? '–' : <Change kind="percent" value={value} />
}

function points(value: string | null) {
  return value === null ? '–' : <Change kind="points" value={value} />
}

export function JournalScreen() {
  return (
    <Page>
      <PageHeader
        title="Journal"
        description="Every name you started researching and every decision you took on one, with the thesis as it stood and the price 3, 6 and 12 months later against the Nifty 500 and the name’s sector. Read from the audit log and the stored closes when you open it, so the funnel’s own picks are measured as they age."
      />
      <JournalCards />
      <RunsCard />
    </Page>
  )
}

function JournalCards() {
  const journal = useJournal()
  if (journal.isPending) {
    return (
      <Card title="How the decisions did">
        <LoadingSkeleton shapes={['summary', 'table']}>Loading the journal.</LoadingSkeleton>
      </Card>
    )
  }
  if (journal.isError) {
    return (
      <Card title="How the decisions did">
        <p role="alert" className={styles.error}>
          {journal.error.message}
        </p>
      </Card>
    )
  }
  return (
    <>
      <SummaryCard journal={journal.data} />
      <EntriesCard journal={journal.data} />
    </>
  )
}

function SummaryCard({ journal }: { journal: Journal }) {
  const thin = journal.horizons.filter((months) =>
    journal.summary.some((row) => row.months === months && row.warning),
  )
  return (
    <Card
      title="How the decisions did"
      description="Each group’s entries whose horizon has passed, measured against the Nifty 500 from the close on the entry day. Price returns on closes adjusted for splits and bonuses; dividends are not counted."
    >
      {thin.length > 0 && (
        <p className={styles.caution} role="note">
          Fewer than {journal.min_matured} entries have matured in a group at{' '}
          {thin.map(monthsText).join(', ')}. With so few, a mean or a share beaten is an anecdote, not evidence, so
          each figure shows how many it rests on.
        </p>
      )}
      <div className={styles.buckets}>
        {(Object.keys(BUCKETS) as JournalBucket[]).map((bucket) => (
          <BucketSummary
            key={bucket}
            bucket={bucket}
            rows={journal.summary.filter((row) => row.bucket === bucket)}
            minimum={journal.min_matured}
          />
        ))}
      </div>
    </Card>
  )
}

function BucketSummary({
  bucket,
  rows,
  minimum,
}: {
  bucket: JournalBucket
  rows: readonly JournalSummary[]
  minimum: number
}) {
  const headingId = useId()
  return (
    <section className={styles.bucket} aria-labelledby={headingId}>
      <h3 id={headingId} className={styles.subheading}>
        {BUCKETS[bucket].name}
      </h3>
      <p className={styles.hint}>{BUCKETS[bucket].hint}</p>
      <ul className={styles.horizonRows}>
        {rows.map((row) => (
          <li key={row.months} className={styles.horizonRow}>
            <span className={styles.horizonName}>{monthsText(row.months)}</span>
            <span className={styles.sample}>
              <span className="tabular">{row.matured}</span> matured
              {row.measured !== row.matured && (
                <>
                  , <span className="tabular">{row.measured}</span> with closes
                </>
              )}
              {row.warning && <span className={styles.few}> · fewer than {minimum}</span>}
            </span>
            {row.measured > 0 && (
              <dl className={styles.figures}>
                <div>
                  <dt>Mean over Nifty 500</dt>
                  <dd>{points(row.mean_over_nifty)}</dd>
                </div>
                <div>
                  <dt>Median</dt>
                  <dd>{points(row.median_over_nifty)}</dd>
                </div>
                <div>
                  <dt>Beat the Nifty 500</dt>
                  <dd>
                    <span className="tabular">
                      {row.beat} of {row.measured}
                    </span>{' '}
                    <span className={styles.muted}>({formatPercent(row.beat_share)})</span>
                  </dd>
                </div>
              </dl>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

function EntriesCard({ journal }: { journal: Journal }) {
  const [filter, setFilter] = useState<Filter>('all')
  const filterId = useId()
  const counts = new Map<Filter, number>([['all', journal.entries.length]])
  for (const entry of journal.entries) counts.set(entry.decision, (counts.get(entry.decision) ?? 0) + 1)
  const shown = journal.entries.filter((entry) => filter === 'all' || entry.decision === filter)
  const filters: readonly { id: Filter; label: string }[] = [
    { id: 'all', label: 'All' },
    ...(Object.keys(DECISIONS) as JournalDecision[]).map((id) => ({ id, label: DECISIONS[id] })),
  ]

  return (
    <Card title="Entries" description="Newest first. Open one for its thesis as it stood and its outcomes.">
      {journal.entries.length === 0 ? (
        <EmptyState icon={NotebookPen} title="No entries yet" compact>
          <p>
            Start research on a name from the <Link to="/screen">Screen</Link> or{' '}
            <Link to="/candidates">Candidates</Link> and it is journaled from that day.
          </p>
        </EmptyState>
      ) : (
        <>
          <div role="group" aria-labelledby={filterId} className={styles.filters}>
            <span id={filterId} className="sr-only">
              Decision
            </span>
            {filters.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={item.id === filter}
                className={styles.filter}
                onClick={() => setFilter(item.id)}
              >
                {item.label} <span className="tabular">{counts.get(item.id) ?? 0}</span>
              </button>
            ))}
          </div>
          {shown.length === 0 ? (
            <p className={styles.hint}>No entry is {DECISIONS[filter as JournalDecision].toLowerCase()}.</p>
          ) : (
            <ul className={styles.entries} aria-label="Entries">
              {shown.map((entry) => (
                <li key={entry.id}>
                  <EntryRow entry={entry} />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  )
}

function horizonBrief(horizon: JournalHorizon) {
  if (!horizon.matured) return <span className={styles.muted}>due {formatIstDate(horizon.day)}</span>
  return horizon.over_nifty === null ? <span className={styles.muted}>no close</span> : points(horizon.over_nifty)
}

function EntryRow({ entry }: { entry: JournalEntry }) {
  return (
    <details className={styles.entry}>
      <summary className={styles.entrySummary}>
        <span className={styles.entryName}>
          <span className={styles.name}>{entry.name}</span>
          <span className={styles.codes}>
            {entry.symbol ?? entry.isin}
            {entry.sector_name ? ` · ${entry.sector_name}` : ''}
          </span>
        </span>
        <span className={styles.entryMeta}>
          <span className={styles.decision} data-decision={entry.decision}>
            {DECISIONS[entry.decision]}
          </span>{' '}
          <span className={styles.muted}>{formatIstDate(entry.day)}</span>
        </span>
        <span className={styles.briefs}>
          {entry.horizons.map((horizon) => (
            <span key={horizon.months} className={styles.brief}>
              <span className={styles.briefLabel}>{horizon.months}m</span> {horizonBrief(horizon)}
            </span>
          ))}
        </span>
      </summary>
      <EntryDetail entry={entry} />
    </details>
  )
}

function EntryDetail({ entry }: { entry: JournalEntry }) {
  return (
    <div className={styles.detail}>
      <p className={styles.note}>
        {DECISIONS[entry.decision]} on {formatIstDateTime(entry.decided_at)}
        {entry.run ? `, research started from the run of ${formatIstDateTime(entry.run.taken_at)}` : ''}.{' '}
        <Link to={`/candidates?isin=${entry.isin}`}>Open on the board</Link>
      </p>
      {entry.reject_reason && (
        <p className={styles.note}>
          <span className={styles.label}>Reason: </span>
          {entry.reject_reason}
        </p>
      )}
      <section className={styles.section} aria-label="Thesis then">
        <h4 className={styles.minorHeading}>Thesis then</h4>
        {entry.thesis_source === 'current' && (
          <p className={styles.caution}>
            The audit log holds no thesis write for this name, so this is the thesis stored now, not as it stood.
          </p>
        )}
        {entry.thesis === null ? (
          <p className={styles.hint}>No thesis was written by then.</p>
        ) : (
          <dl className={styles.thesis}>
            {THESIS.filter((field) => entry.thesis?.[field.key]).map((field) => (
              <div key={field.key}>
                <dt>{field.label}</dt>
                <dd>{entry.thesis?.[field.key]}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>
      <section className={styles.section} aria-label="Outcomes">
        <h4 className={styles.minorHeading}>Outcomes</h4>
        <p className={styles.hint}>
          {entry.start
            ? `From the close of ${formatIstDate(entry.start.day)}, ${formatInr(entry.start.close)}.`
            : `No close for ${entry.symbol ?? entry.name} on ${formatIstDate(entry.day)} or the 7 days before.`}
        </p>
        {entry.sector_basis && <p className={styles.hint}>{entry.sector_basis}</p>}
        <ul className={styles.outcomes}>
          {entry.horizons.map((horizon) => (
            <li key={horizon.months} className={styles.outcome}>
              <Outcome horizon={horizon} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function Outcome({ horizon }: { horizon: JournalHorizon }) {
  if (!horizon.matured) {
    return (
      <p className={styles.note}>
        <span className={styles.label}>{monthsText(horizon.months)}: </span>Due on {formatIstDate(horizon.day)}
      </p>
    )
  }
  return (
    <>
      <p className={styles.note}>
        <span className={styles.label}>{monthsText(horizon.months)}: </span>
        to {formatIstDate(horizon.day)}
        {horizon.end ? `, close of ${formatIstDate(horizon.end.day)} ${formatInr(horizon.end.close)}` : ''}
      </p>
      <dl className={styles.figures}>
        <div>
          <dt>Return</dt>
          <dd>{percent(horizon.name_return)}</dd>
        </div>
        <div>
          <dt>Nifty 500</dt>
          <dd>{percent(horizon.nifty_return)}</dd>
        </div>
        <div>
          <dt>Sector</dt>
          <dd>{percent(horizon.sector_return)}</dd>
        </div>
        <div>
          <dt>Over Nifty 500</dt>
          <dd>{points(horizon.over_nifty)}</dd>
        </div>
        <div>
          <dt>Over sector</dt>
          <dd>{points(horizon.over_sector)}</dd>
        </div>
      </dl>
      {horizon.notes.map((note) => (
        <p key={note} className={styles.hint}>
          {note}
        </p>
      ))}
    </>
  )
}

function RunsCard() {
  const runs = useRunsForward()
  return (
    <Card
      title="Research runs going forward"
      description="Every stored research run judged as it was taken, themes and activity included: its top third of sectors by composite against its bottom third, each sector’s own index over the 3 and 6 months after the run. The backtest on the Sectors screen cannot judge factors 1 and 2; this can, as runs age."
    >
      {runs.isPending && <LoadingSkeleton shapes={['table']}>Loading the runs.</LoadingSkeleton>}
      {runs.isError && (
        <p role="alert" className={styles.error}>
          {runs.error.message}
        </p>
      )}
      {runs.data && <RunsView runs={runs.data} />}
    </Card>
  )
}

function RunsView({ runs }: { runs: RunsForward }) {
  if (runs.runs.length === 0) {
    return (
      <EmptyState icon={Timer} title="No research run yet" compact>
        <p>
          Take one on the <Link to="/sectors">Sectors</Link> screen. It is judged here 3 months later.
        </p>
      </EmptyState>
    )
  }
  return (
    <>
      {runs.first_due && (
        <p className={styles.caution} role="note">
          No run has matured yet; first due on {formatIstDate(runs.first_due)}.
        </p>
      )}
      <div className={styles.buckets}>
        {runs.summary.map((summary) => (
          <RunSummaryView key={summary.months} summary={summary} minimum={runs.min_runs} />
        ))}
      </div>
      <p className={styles.hint}>{runs.thirds}</p>
      <ul className={styles.entries} aria-label="Runs">
        {runs.runs.map((run) => (
          <li key={run.id}>
            <RunRow run={run} />
          </li>
        ))}
      </ul>
    </>
  )
}

function RunSummaryView({ summary, minimum }: { summary: RunSummary; minimum: number }) {
  const stats = summary.stats
  return (
    <section className={styles.bucket} aria-label={`Runs over ${monthsText(summary.months)}`}>
      <h3 className={styles.subheading}>Over {monthsText(summary.months)}</h3>
      <p className={styles.sample}>
        <span className="tabular">{summary.matured}</span> {summary.matured === 1 ? 'run' : 'runs'} matured
      </p>
      {stats === null ? (
        <p className={styles.caution}>
          The summary waits for {minimum} matured runs. Fewer say nothing about the model, and runs close together share
          most of their window.
        </p>
      ) : (
        <dl className={styles.figures}>
          <div>
            <dt>Hit rate</dt>
            <dd>
              <span className="tabular">{formatPercent(stats.hit_rate)}</span>{' '}
              <span className={styles.muted}>
                {stats.hits} of {stats.runs}
              </span>
            </dd>
          </div>
          <div>
            <dt>Mean spread</dt>
            <dd>{points(stats.mean_spread)}</dd>
          </div>
          <div>
            <dt>Median spread</dt>
            <dd>{points(stats.median_spread)}</dd>
          </div>
          <div>
            <dt>Top third less Nifty 500</dt>
            <dd>{points(stats.mean_top_less_nifty)}</dd>
          </div>
        </dl>
      )}
    </section>
  )
}

function windowBrief(window: RunWindow) {
  if (!window.matured) return <span className={styles.muted}>due {formatIstDate(window.day)}</span>
  return window.spread === null ? <span className={styles.muted}>not tested</span> : points(window.spread)
}

function RunRow({ run }: { run: RunOutcome }) {
  return (
    <details className={styles.entry}>
      <summary className={styles.entrySummary}>
        <span className={styles.entryName}>
          <span className={styles.name}>Run of {formatIstDateTime(run.taken_at)}</span>
          <span className={styles.codes}>
            {run.factors.map((factor) => factor.name).join(', ') || 'No factor weighed'}
          </span>
        </span>
        <span className={styles.briefs}>
          {run.windows.map((window) => (
            <span key={window.months} className={styles.brief}>
              <span className={styles.briefLabel}>{window.months}m spread</span> {windowBrief(window)}
            </span>
          ))}
        </span>
      </summary>
      <div className={styles.detail}>
        <section className={styles.section} aria-label="Factors weighed">
          <h4 className={styles.minorHeading}>Factors weighed</h4>
          <ul className={styles.plainList}>
            {run.factors.map((factor) => (
              <li key={factor.factor}>
                {factor.name}, weight <span className="tabular">{formatExact(factor.weight)}</span>
                {factor.scored ? '' : ' (no Z in this run)'}
              </li>
            ))}
          </ul>
          <p className={styles.hint}>
            {run.sectors_with_composite} {run.sectors_with_composite === 1 ? 'sector' : 'sectors'} with a composite.
          </p>
        </section>
        {run.windows.map((window) => (
          <RunWindowView key={window.months} window={window} />
        ))}
      </div>
    </details>
  )
}

function RunWindowView({ window }: { window: RunWindow }) {
  const label = `${monthsText(window.months)}`
  if (!window.matured) {
    return (
      <p className={styles.note}>
        <span className={styles.label}>{label}: </span>Due on {formatIstDate(window.day)}
      </p>
    )
  }
  return (
    <section className={styles.section} aria-label={`Over ${label}`}>
      <p className={styles.note}>
        <span className={styles.label}>{label}: </span>to {formatIstDate(window.day)}
        {window.third === 0 ? `, not tested: ${window.sectors} sectors had a composite and a return.` : ''}
      </p>
      {window.third !== 0 && (
        <>
          <dl className={styles.figures}>
            <div>
              <dt>Top third</dt>
              <dd>{percent(window.top_return)}</dd>
            </div>
            <div>
              <dt>Bottom third</dt>
              <dd>{percent(window.bottom_return)}</dd>
            </div>
            <div>
              <dt>Spread</dt>
              <dd>{points(window.spread)}</dd>
            </div>
            <div>
              <dt>Nifty 500</dt>
              <dd>{percent(window.nifty_return)}</dd>
            </div>
          </dl>
          <div className={styles.thirds}>
            {(['top', 'bottom'] as const).map((side) => (
              <div key={side}>
                <h5 className={styles.minorHeading}>{side === 'top' ? 'Top third' : 'Bottom third'}</h5>
                <ul className={styles.plainList}>
                  {window[side].map((sector) => (
                    <li key={sector.code} className={styles.sectorLine}>
                      <span>
                        {sector.name} <span className={styles.muted}>{formatZ(sector.composite)}</span>
                      </span>
                      {percent(sector.sector_return)}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
