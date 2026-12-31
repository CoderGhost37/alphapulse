import { Briefcase } from 'lucide-react'
import type { ReactNode } from 'react'
import { usePositions, type Position, type PositionTotals, type PositionVersus } from '../api/positions'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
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
  longTermLine,
  marketLine,
  priceLabel,
  sharesLine,
  stopLine,
  stopNote,
  syncedLine,
  taxLine,
  totalTaxNote,
  versusTitle,
  waitLine,
  withoutEntryNote,
} from './positionSentences'

function Lines({ children }: { children: ReactNode }) {
  return <div className={styles.lines}>{children}</div>
}

function Note({ children }: { children: ReactNode }) {
  return children === null ? null : <span className={styles.note}>{children}</span>
}

function Versus({ found }: { found: PositionVersus }) {
  if (found.excess_pct === null) return <Note>{`${found.index}: ${found.reason ?? 'no comparison'}`}</Note>
  return (
    <span className={styles.versus}>
      <span className={styles.note}>{found.index}</span>
      <Change kind="points" value={found.excess_pct} />
    </span>
  )
}

const COLUMNS: readonly Column<Position>[] = [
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
          <Note>{p.entry_missing}</Note>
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
        WORDS.noPrice
      ) : (
        <Lines>
          <span>{formatInr(p.price.price)}</span>
          <Note>{priceLabel(p.price)}</Note>
        </Lines>
      ),
  },
  {
    id: 'gain',
    header: WORDS.gain,
    numeric: true,
    cell: (p) => (
      <Lines>
        <span>{formatInr(p.value)}</span>
        {p.gain !== null && <Change kind="inr" value={p.gain} />}
        {p.gain_pct !== null && <Change kind="percent" value={p.gain_pct} />}
      </Lines>
    ),
  },
  {
    id: 'today',
    header: WORDS.today,
    numeric: true,
    cell: (p) =>
      p.day_change === null ? (
        '—'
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
        '—'
      ) : (
        <Lines>
          {p.versus.map((found) => (
            <Versus key={found.index} found={found} />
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
          {p.stop.met ? <StatusBadge status="warning" label="Stop met" /> : null}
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
    cell: (p) => <Note>{longTermLine(p) ?? p.terms_missing ?? '—'}</Note>,
  },
  {
    id: 'tax',
    header: WORDS.tax,
    cell: (p) => (
      <Lines>
        <span>{taxLine(p.tax)}</span>
        <Note>{waitLine(p.tax)}</Note>
      </Lines>
    ),
  },
]

function Figure({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={styles.figure}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function Totals({ totals }: { totals: PositionTotals }) {
  return (
    <Card title={WORDS.portfolio}>
      <dl className={styles.figures}>
        <Figure label={WORDS.value}>{formatInr(totals.value)}</Figure>
        <Figure label={WORDS.invested}>{formatInr(totals.invested)}</Figure>
        <Figure label={WORDS.gain}>
          <Lines>
            <Change kind="inr" value={totals.gain} />
            {totals.gain_pct !== null && <Change kind="percent" value={totals.gain_pct} />}
            <Note>{withoutEntryNote(totals.without_entry)}</Note>
          </Lines>
        </Figure>
        <Figure label={WORDS.today}>
          <Lines>
            <Change kind="inr" value={totals.day_change} />
            {totals.day_change_pct !== null && <Change kind="percent" value={totals.day_change_pct} />}
          </Lines>
        </Figure>
        {totals.versus.map((found) => (
          <Figure key={found.index} label={versusTitle(found.index)}>
            {found.excess_pct === null ? <Note>{found.reason}</Note> : <Change kind="points" value={found.excess_pct} />}
          </Figure>
        ))}
        <Figure label={WORDS.tax}>
          <Lines>
            <span>{taxLine(totals.tax)}</span>
            <Note>{totalTaxNote(totals.tax_unestimated)}</Note>
          </Lines>
        </Figure>
        <Figure label={WORDS.stopsMet}>{totals.stops_met}</Figure>
      </dl>
    </Card>
  )
}

export function PositionsScreen() {
  const { data, isPending, isError } = usePositions()
  if (isPending) return <LoadingSkeleton shapes={['summary', 'table']}>{WORDS.loading}</LoadingSkeleton>
  if (isError) return <EmptyState icon={Briefcase} title={WORDS.failed} />
  const meta = [marketLine(data), syncedLine(data), callsFromLine(data)].filter((line) => line !== null)
  return (
    <Page>
      <PageHeader
        title={WORDS.page}
        description={WORDS.description}
        meta={meta.map((line) => (
          <span key={line}>{line}</span>
        ))}
      />
      {data.positions.length === 0 ? (
        <EmptyState icon={Briefcase} title={WORDS.empty} />
      ) : (
        <>
          <Totals totals={data.totals} />
          <Card title={WORDS.holdings}>
            <DataTable caption={WORDS.holdings} columns={COLUMNS} rows={data.positions} rowKey={(p) => p.isin} stacked />
          </Card>
        </>
      )}
    </Page>
  )
}
