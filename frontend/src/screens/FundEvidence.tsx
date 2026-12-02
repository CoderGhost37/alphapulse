import Big from 'big.js'
import { useFundBacktest, type FundBacktestMonth, type FundSelectionResult } from '../api/backtesting'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { formatIstDate, formatMonthName, istDateOf } from '../lib/format'
import styles from './FundEvidence.module.css'

function Selection({ result, start }: { result: FundSelectionResult; start: string | null }) {
  return (
    <div className={styles.selection}>
      {result.return_pct !== null && <Change kind="percent" value={result.return_pct} />}
      {result.reason && <p>{result.reason}</p>}
      {result.names > 0 && (
        <small>
          {result.priced} of {result.names} stocks priced
        </small>
      )}
      {result.imported_at && (
        <small>
          File imported {formatIstDate(result.imported_at)}
          {start && istDateOf(result.imported_at) > start && ' (after test entry)'}
        </small>
      )}
      {result.schemes_read !== null && result.schemes_expected !== null && (
        <small>
          Scheme coverage {result.schemes_read}/{result.schemes_expected}
        </small>
      )}
    </div>
  )
}

const columns: Column<FundBacktestMonth>[] = [
  { id: 'month', header: 'Disclosure', cell: (row) => <strong>{formatMonthName(row.month)}</strong> },
  {
    id: 'dates',
    header: 'Test window',
    cell: (row) => (
      <>
        {row.start ? formatIstDate(row.start) : 'Start pending'} to {row.end ? formatIstDate(row.end) : 'end pending'}
      </>
    ),
  },
  { id: 'picks', header: 'Fund picks', cell: (row) => <Selection result={row.picks} start={row.start} /> },
  { id: 'conviction', header: 'Bought more', cell: (row) => <Selection result={row.conviction} start={row.start} /> },
  {
    id: 'benchmark',
    header: 'Nifty 50',
    cell: (row) => (row.nifty_pct === null ? row.window_reason : <Change kind="percent" value={row.nifty_pct} />),
  },
]
const labelledColumns = columns.map((column) => ({
  ...column,
  cell: (row: FundBacktestMonth) => (
    <>
      <span className={styles.label}>{column.header} </span>
      {column.cell(row)}
    </>
  ),
}))

function MatchedMonths({ months }: { months: FundBacktestMonth[] }) {
  let pairs = 0
  let picksAhead = 0
  let convictionAhead = 0
  for (const { picks, conviction, nifty_pct } of months) {
    if (picks.return_pct === null || conviction.return_pct === null || nifty_pct === null) continue
    pairs++
    if (Big(picks.return_pct).gt(nifty_pct)) picksAhead++
    if (Big(conviction.return_pct).gt(nifty_pct)) convictionAhead++
  }
  if (!pairs) return <p>No month yet has a return for both lists and the index.</p>
  return (
    <p>
      Both lists and the index have returns for{' '}
      <strong>
        {pairs} of {months.length} disclosure {months.length === 1 ? 'month' : 'months'}
      </strong>
      . Fund picks beat the Nifty 50 in{' '}
      <strong>
        {picksAhead} of {pairs}
      </strong>{' '}
      and Bought more in{' '}
      <strong>
        {convictionAhead} of {pairs}
      </strong>
      , at the precision shown.
    </p>
  )
}

export function FundEvidence() {
  const query = useFundBacktest()
  return (
    <Card
      title="Fund lists · one-month selection tests"
      description="Compare the stocks selected from each disclosure month with the Nifty 50 price index over the same trading dates."
    >
      {query.isPending ? (
        <LoadingSkeleton shapes={['table']}>Loading the fund selection tests.</LoadingSkeleton>
      ) : query.isError ? (
        <div role="alert">
          <p>{query.error.message}</p>
          <Button onClick={() => void query.refetch()}>Try again</Button>
        </div>
      ) : (
        <>
          <p>
            Fund picks uses its target weights. The live plan also keeps holdings through rank 35 and rebalances a pick
            when it is at least one percentage point off target. The monthly test measures selection before those
            decisions. Bought more gives each qualifying stock equal weight for this test. A January disclosure, for
            example, uses the first March close to enter and the first April close to exit.
          </p>
          {query.data.months.length > 0 ? (
            <>
              <MatchedMonths months={query.data.months} />
              <DataTable
                caption="Monthly fund selections and Nifty 50 returns"
                columns={labelledColumns}
                rows={query.data.months.toReversed()}
                rowKey={(row) => row.month}
                stacked
              />
            </>
          ) : (
            <p>No monthly fund disclosures are stored yet.</p>
          )}
          <section>
            <h3 className={styles.heading}>Assumptions and data gaps</h3>
            <ul className={styles.caveats}>
              {query.data.caveats.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </section>
        </>
      )}
    </Card>
  )
}
