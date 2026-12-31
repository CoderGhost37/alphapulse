import { Briefcase } from 'lucide-react'
import type { ReactNode } from 'react'
import { usePositions, type Position, type Positions, type PositionVersus } from '../api/positions'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { formatInr } from '../lib/format'
import styles from './PositionsScreen.module.css'
import {
  WORDS,
  averageLine,
  buysLine,
  callLabel,
  callNote,
  callsFromLine,
  dayChangeNote,
  incompleteLine,
  leftOutNote,
  longTermLine,
  marketLine,
  notLive,
  priceLabel,
  sharesLine,
  staleCallsLine,
  staleLine,
  stopLine,
  stopNote,
  stopsNote,
  syncedLine,
  taxLine,
  versusNote,
  versusTitle,
} from './positionSentences'

function Lines({ children }: { children: ReactNode }) {
  return <div className={styles.lines}>{children}</div>
}

function Note({ children }: { children: ReactNode }) {
  return children === null ? null : <span className={styles.note}>{children}</span>
}

function Versus({ found }: { found: PositionVersus }) {
  return (
    <Lines>
      <span className={styles.versus}>
        <span className={styles.note}>{found.index}</span>
        {found.excess_pct === null ? WORDS.none : <Change kind="points" value={found.excess_pct} />}
      </span>
    </Lines>
  )
}

const CELLS: readonly Column<Position>[] = [
  {
    id: 'holding',
    header: WORDS.holding,
    cell: (p) => (
      <Lines>
        <strong>{p.symbol ?? p.name}</strong>
        <Note>{sharesLine(p)}</Note>
        {p.reconciliation === 'unreconciled' && <StatusBadge status="unreconciled" />}
      </Lines>
    ),
  },
  {
    id: 'entry',
    header: WORDS.entry,
    cell: (p) =>
      p.entry === null ? (
        <Lines>
          <span>{WORDS.costUnknown}</span>
          {p.unsettled === null && <Note>{p.entry_missing}</Note>}
        </Lines>
      ) : (
        <Lines>
          <span className="tabular">{averageLine(p)}</span>
          <Note>{buysLine(p)}</Note>
        </Lines>
      ),
  },
  {
    id: 'price',
    header: WORDS.price,
    numeric: true,
    cell: (p) =>
      p.price === null ? (
        <Lines>
          <span>{WORDS.noPrice}</span>
          <Note>{p.quote_left_out}</Note>
        </Lines>
      ) : (
        <Lines>
          <span>{formatInr(p.price.price)}</span>
          <Note>{priceLabel(p.price)}</Note>
          <Note>{p.quote_left_out}</Note>
        </Lines>
      ),
  },
  {
    id: 'value',
    header: WORDS.value,
    numeric: true,
    cell: (p) => (
      <Lines>
        <span>{p.value === null ? WORDS.noValue : formatInr(p.value)}</span>
        <Note>{p.unsettled}</Note>
      </Lines>
    ),
  },
  {
    id: 'gain',
    header: WORDS.gain,
    numeric: true,
    cell: (p) =>
      p.gain === null ? (
        <Lines>
          <span>{WORDS.notKnown}</span>
          <Note>{p.gain_missing}</Note>
        </Lines>
      ) : (
        <Lines>
          <Change kind="inr" value={p.gain} />
          {p.gain_pct !== null && <Change kind="percent" value={p.gain_pct} />}
        </Lines>
      ),
  },
  {
    id: 'today',
    header: WORDS.dayChange,
    numeric: true,
    cell: (p) =>
      p.day_change === null ? (
        WORDS.none
      ) : (
        <Lines>
          <Change kind="inr" value={p.day_change} />
          {p.day_change_pct !== null && <Change kind="percent" value={p.day_change_pct} />}
        </Lines>
      ),
  },
  {
    id: 'versus',
    header: WORDS.versus,
    cell: (p) =>
      p.versus.length === 0 ? (
        WORDS.none
      ) : (
        <Lines>
          {p.versus.map((found) => (
            <Versus key={found.index} found={found} />
          ))}
          {[...new Set(p.versus.map(versusNote))].map((note) => (
            <Note key={note}>{note}</Note>
          ))}
        </Lines>
      ),
  },
  {
    id: 'stop',
    header: WORDS.stop,
    cell: (p) =>
      p.stop === null ? (
        <Note>{p.stop_missing}</Note>
      ) : (
        <Lines>
          <span>{stopLine(p.stop)}</span>
          {p.stop.met ? <StatusBadge status="warning" label={WORDS.stopMet} /> : null}
          <Note>{stopNote(p.stop)}</Note>
        </Lines>
      ),
  },
  {
    id: 'call',
    header: WORDS.call,
    cell: (p) =>
      p.call === null ? (
        <Note>{p.call_missing}</Note>
      ) : (
        <Lines>
          <span>{callLabel(p.call)}</span>
          <Note>{callNote(p.call)}</Note>
        </Lines>
      ),
  },
  {
    id: 'longterm',
    header: WORDS.longTerm,
    cell: (p) => <Note>{longTermLine(p) ?? p.turning_missing ?? WORDS.none}</Note>,
  },
  {
    id: 'tax',
    header: WORDS.tax,
    cell: (p) => (
      <Lines>
        <span>{taxLine(p.tax)}</span>
        {p.entry !== null && <Note>{p.tax.refused}</Note>}
      </Lines>
    ),
  },
]

// On a phone the rows stack and the headers leave the screen, so each cell carries its own name there.
const COLUMNS: readonly Column<Position>[] = CELLS.map((column) =>
  column.id === 'holding'
    ? column
    : {
        ...column,
        cell: (p) => (
          <>
            <span aria-hidden className={styles.label}>
              {column.header}
            </span>
            {column.cell(p)}
          </>
        ),
      },
)

function Figure({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.figure}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Totals({ read }: { read: Positions }) {
  const { totals, positions } = read
  const leftOut = (count: number) => <Note>{leftOutNote(count, positions.length)}</Note>
  return (
    <Card title={WORDS.portfolio}>
      <dl className={styles.figures}>
        <Figure label={WORDS.value}>
          <Lines>
            <span>{totals.value === null ? WORDS.notKnown : formatInr(totals.value)}</span>
            {leftOut(totals.value_left_out)}
          </Lines>
        </Figure>
        <Figure label={WORDS.gain}>
          <Lines>
            {totals.gain === null ? <span>{WORDS.notKnown}</span> : <Change kind="inr" value={totals.gain} />}
            {totals.gain_pct !== null && <Change kind="percent" value={totals.gain_pct} />}
            {leftOut(totals.gain_left_out)}
          </Lines>
        </Figure>
        <Figure label={WORDS.invested}>
          <Lines>
            <span>{totals.invested === null ? WORDS.notKnown : formatInr(totals.invested)}</span>
            {leftOut(totals.gain_left_out)}
          </Lines>
        </Figure>
        <Figure label={WORDS.dayChange}>
          <Lines>
            {totals.day_change === null ? <span>{WORDS.none}</span> : <Change kind="inr" value={totals.day_change} />}
            {totals.day_change_pct !== null && <Change kind="percent" value={totals.day_change_pct} />}
            <Note>{dayChangeNote(read)}</Note>
          </Lines>
        </Figure>
        {totals.versus.map((found) => (
          <Figure key={found.index} label={versusTitle(found.index)}>
            <Lines>
              {found.excess_pct === null ? <span>{WORDS.none}</span> : <Change kind="points" value={found.excess_pct} />}
              <Note>{versusNote(found)}</Note>
              {leftOut(totals.versus_left_out)}
            </Lines>
          </Figure>
        ))}
        <Figure label={WORDS.tax}>
          <Lines>
            <span>{taxLine(totals.tax)}</span>
            <Note>{totals.tax.refused}</Note>
            {leftOut(totals.tax_left_out)}
            <Note>{read.tax_note}</Note>
          </Lines>
        </Figure>
        <Figure label={WORDS.stopsMet}>
          <Lines>
            <span>{totals.stops_met ?? WORDS.notKnown}</span>
            <Note>{stopsNote(totals.stops_left_out, positions.length)}</Note>
          </Lines>
        </Figure>
      </dl>
    </Card>
  )
}

/** `staleSince` is when a reading that could not be refreshed was read, null for a current one. */
function Read({ read, staleSince }: { read: Positions; staleSince: number | null }) {
  const stale = staleSince !== null
  const meta = [
    stale ? staleLine(staleSince) : marketLine(read),
    syncedLine(read),
    incompleteLine(read),
    stale ? staleCallsLine(read) : callsFromLine(read),
  ].filter((line) => line !== null)
  if (read.positions.length === 0 && !read.incomplete_sync) return <EmptyState icon={Briefcase} title={WORDS.empty} />
  return (
    <>
      <div className={styles.meta}>
        {meta.map((line) => (
          <span key={line}>{line}</span>
        ))}
      </div>
      <Totals read={read} />
      <Card title={WORDS.holdings}>
        <DataTable caption={WORDS.holdings} columns={COLUMNS} rows={stale ? read.positions.map(notLive) : read.positions} rowKey={(p) => p.isin} stacked />
      </Card>
    </>
  )
}

export function PositionsScreen() {
  const { data, dataUpdatedAt, isPending, isError, isPaused, isFetching, refetch } = usePositions()
  return (
    <Page>
      <PageHeader title={WORDS.page} description={WORDS.description} />
      {isPending && <LoadingSkeleton shapes={['summary', 'table']}>{WORDS.loading}</LoadingSkeleton>}
      {isError && <LoadFailed message={WORDS.failed} onRetry={() => void refetch()} retrying={isFetching} />}
      {data === null && !isError && <LoadFailed message={WORDS.locked} onRetry={() => void refetch()} retrying={isFetching} />}
      {data && <Read read={data} staleSince={isError || isPaused ? dataUpdatedAt : null} />}
    </Page>
  )
}
