import { Layers } from 'lucide-react'
import { useId, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import { showsPortfolio, usePortfolioAccess } from '../api/auth'
import { useFundPicks, type FundPick, type FundPicks, type PicksMonth, type PicksMover } from '../api/picks'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { NativeSelect } from '../components/ui/native-select'
import { formatMonthName, formatPercent, formatRupees } from '../lib/format'
import { ConvictionList } from './ConvictionList'
import styles from './FundPicksScreen.module.css'

const LISTS = [
  { id: 'top', label: (picks: FundPicks) => `Top ${picks.picks.length}` },
  { id: 'bought', label: () => 'Most bought' },
  { id: 'sold', label: () => 'Most sold' },
  { id: 'moved', label: () => 'New and dropped' },
  { id: 'conviction', label: () => 'Bought more' },
] as const

type ListId = (typeof LISTS)[number]['id']

function listOf(value: string | null): ListId {
  return LISTS.find((list) => list.id === value)?.id ?? 'top'
}

export function FundPicksScreen() {
  const [params, setParams] = useSearchParams()
  const month = params.get('month')
  const reading = useFundPicks(month)
  const shown = reading.data?.kind === 'list' ? reading.data.picks : null
  const monthId = useId()

  function chooseMonth(next: string) {
    const changed = new URLSearchParams(params)
    if (shown && next === shown.months[0]) changed.delete('month')
    else changed.set('month', next)
    setParams(changed)
  }

  return (
    <Page>
      <PageHeader
        title="Fund picks"
        description={shown ? <Coverage month={shown.month} /> : undefined}
        actions={
          shown && shown.months.length > 1 ? (
            <label className={styles.month} htmlFor={monthId}>
              <span>Month</span>
              <NativeSelect id={monthId} value={shown.month.month} onChange={(event) => chooseMonth(event.target.value)}>
                {shown.months.map((option) => (
                  <option key={option} value={option}>
                    {formatMonthName(option)}
                  </option>
                ))}
              </NativeSelect>
            </label>
          ) : undefined
        }
      />
      {reading.isPending && <LoadingSkeleton shapes={['summary', 'table']}>Loading the fund list.</LoadingSkeleton>}
      {reading.isError && <LoadFailed message={reading.error.message} onRetry={() => void reading.refetch()} retrying={reading.isFetching} />}
      {reading.data?.kind === 'missing' && (
        <EmptyState icon={Layers} title="No fund list yet">
          {month ? (
            <p>{reading.data.detail}</p>
          ) : (
            <p>The first month of fund holdings has not been loaded yet. The list appears here once it is.</p>
          )}
        </EmptyState>
      )}
      {shown && <Lists picks={shown} list={listOf(params.get('list'))} />}
    </Page>
  )
}

function Coverage({ month }: { month: PicksMonth }) {
  return (
    <>
      <strong>{formatMonthName(month.month)}</strong> · {month.schemes_read} of {month.schemes_expected} schemes read
      {month.previous_month
        ? `, ${month.schemes_compared} of them compared with ${formatMonthName(month.previous_month)}.`
        : '.'}
    </>
  )
}

function Lists({ picks, list }: { picks: FundPicks; list: ListId }) {
  const [params] = useSearchParams()
  const newer = picks.newer_month
  function href(id: ListId) {
    const next = new URLSearchParams(params)
    if (id === 'top') next.delete('list')
    else next.set('list', id)
    return { search: next.toString() }
  }
  return (
    <>
      {newer && (
        <p className={styles.newer}>
          {formatMonthName(newer.month)} is in, but covers only {newer.schemes_read} of {newer.schemes_expected} schemes, so the{' '}
          {formatMonthName(picks.month.month)} list stands.
        </p>
      )}
      <section className={styles.method} aria-labelledby="picks-method">
        <h2 id="picks-method">How this list is made</h2>
        {picks.method.map((line) => (
          <p key={line}>{line}</p>
        ))}
      </section>
      <div>
        <nav className={styles.tabs} aria-label="Fund lists">
          <ul>
            {LISTS.map((option) => (
              <li key={option.id}>
                <Link to={href(option.id)} className={styles.tab} aria-current={option.id === list ? 'page' : undefined} replace>
                  {option.label(picks)}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
        <ListBody picks={picks} list={list} />
      </div>
    </>
  )
}

function ListBody({ picks, list }: { picks: FundPicks; list: ListId }) {
  const mayShow = showsPortfolio(usePortfolioAccess())
  const now = formatMonthName(picks.month.month, { year: false })
  const before = picks.month.previous_month ? formatMonthName(picks.month.previous_month, { year: false }) : null
  switch (list) {
    case 'top':
      return (
        <>
          <Table caption={`${formatMonthName(picks.month.month)} top ${picks.picks.length} stocks`} columns={topColumns(before, picks.picks, mayShow)} rows={picks.picks} />
          <p className={styles.note}>
            {before ? `Arrows show places gained or lost since ${before}. ` : ''}Schemes that bought and schemes that sold count the schemes that bought or sold
            shares of each stock in {now}.
          </p>
        </>
      )
    case 'bought':
      return (
        <Table
          caption={`Stocks most funds bought in ${now}`}
          columns={moverColumns(before, 'Net buyers', (row) => row.net_buyers)}
          rows={picks.most_bought}
          empty={`No stock had more funds buying than selling in ${now}.`}
        />
      )
    case 'sold':
      return (
        <Table
          caption={`Stocks most funds sold in ${now}`}
          columns={moverColumns(before, 'Net sellers', (row) => -row.net_buyers)}
          rows={picks.most_sold}
          empty={`No stock had more funds selling than buying in ${now}.`}
        />
      )
    case 'moved':
      return (
        <div className={styles.moved}>
          <section aria-labelledby="picks-entered">
            <h2 id="picks-entered" className={styles.subhead}>
              New to the list
            </h2>
            <Table caption={`Stocks new to the list in ${now}`} columns={movedColumns(before)} rows={picks.entered} empty={`No stock joined the list in ${now}.`} />
          </section>
          <section aria-labelledby="picks-left">
            <h2 id="picks-left" className={styles.subhead}>
              Dropped from the list
            </h2>
            <Table caption={`Stocks dropped from the list in ${now}`} columns={movedColumns(before)} rows={picks.left} empty={`No stock left the list in ${now}.`} />
          </section>
        </div>
      )
    case 'conviction':
      return <ConvictionList month={picks.month.month} />
  }
}

interface Ranked {
  isin: string
  rank: number
  previous_rank: number | null
}

function Table<Row extends Ranked>({ caption, columns, rows, empty }: { caption: string; columns: readonly Column<Row>[]; rows: readonly Row[]; empty?: string }) {
  return (
    <div className={styles.table}>
      <DataTable caption={caption} columns={columns} rows={rows} rowKey={(row) => row.isin} empty={empty && <p className={styles.empty}>{empty}</p>} />
    </div>
  )
}

function RankCell({ row, before }: { row: Ranked; before: string | null }) {
  return (
    <span className={styles.rank}>
      <strong>{row.rank}</strong>
      {before && <RankChange row={row} before={before} />}
    </span>
  )
}

function RankChange({ row, before }: { row: Ranked; before: string }): ReactNode {
  const previous = row.previous_rank
  if (previous === null) return <span className={styles.change}>New</span>
  const places = previous - row.rank
  const text = places === 0 ? 'Same' : `${places > 0 ? '↑' : '↓'} ${Math.abs(places)}`
  return (
    <span className={styles.change} title={`${before} rank ${previous}`}>
      <span aria-hidden>{text}</span>
      <span className="sr-only">{places === 0 ? `, same as ${before}` : `, ${before} rank ${previous}`}</span>
    </span>
  )
}

function figure(value: ReactNode) {
  return <span className={styles.figure}>{value}</span>
}

function company(row: { name: string }) {
  return <span className={styles.company}>{row.name}</span>
}

function topColumns(before: string | null, rows: readonly FundPick[], mayShow: boolean): Column<FundPick>[] {
  // The api leaves `held` out while the portfolio is locked, and the column goes with it.
  const holdings = mayShow && rows.every((row) => row.held !== null)
  const columns: Column<FundPick>[] = [
    { id: 'rank', header: 'Rank', cell: (row) => <RankCell row={row} before={before} /> },
    { id: 'company', header: 'Company', cell: company },
    { id: 'target', header: 'Target share', numeric: true, cell: (row) => figure(formatPercent(row.target_weight_pct)) },
    { id: 'schemes', header: 'Schemes holding', numeric: true, cell: (row) => figure(row.standing.schemes) },
    { id: 'bought', header: 'Schemes that bought', numeric: true, cell: (row) => figure(row.standing.added + row.standing.increased) },
    { id: 'sold', header: 'Schemes that sold', numeric: true, cell: (row) => figure(row.standing.reduced + row.standing.removed) },
    { id: 'price', header: 'Last price', numeric: true, cell: (row) => figure(formatRupees(row.price?.close)) },
  ]
  if (holdings) columns.push({ id: 'held', header: 'You hold it', cell: (row) => (row.held ? 'Yes' : 'No') })
  return columns
}

function moverColumns(before: string | null, net: string, netOf: (row: PicksMover) => number): Column<PicksMover>[] {
  return [
    { id: 'rank', header: 'Rank', cell: (row) => <RankCell row={row} before={before} /> },
    { id: 'company', header: 'Company', cell: company },
    { id: 'bought', header: 'Schemes that bought', numeric: true, cell: (row) => figure(row.added + row.increased) },
    { id: 'sold', header: 'Schemes that sold', numeric: true, cell: (row) => figure(row.reduced + row.removed) },
    { id: 'net', header: net, numeric: true, cell: (row) => figure(netOf(row)) },
  ]
}

function movedColumns(before: string | null): Column<PicksMover>[] {
  return [
    { id: 'rank', header: 'Rank now', cell: (row) => <strong>{row.rank}</strong> },
    { id: 'company', header: 'Company', cell: company },
    {
      id: 'before',
      header: before ? `Rank in ${before}` : 'Rank before',
      cell: (row) => (row.previous_rank === null ? 'Not ranked' : row.previous_rank),
    },
  ]
}
