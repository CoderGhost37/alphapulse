import { ChevronDown } from 'lucide-react'
import { Fragment, useId, useState, type ReactNode } from 'react'
import { showsPortfolio, usePortfolioAccess } from '../api/auth'
import { useConvictionStock, useFundConviction, type ConvictionMonth, type ConvictionRow, type ConvictionScheme } from '../api/picks'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { DataTable, type Column } from '../components/DataTable'
import tableStyles from '../components/DataTable.module.css'
import { LoadFailed } from '../components/LoadFailed'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table'
import { formatMonthName, formatMonthsRunning, formatPercent, formatPoints } from '../lib/format'
import styles from './FundPicksScreen.module.css'

const STATUS: Record<ConvictionScheme['status'], string> = {
  increased: 'Bought more',
  added: 'Bought for the first time',
  held: 'Held',
  reduced: 'Sold some',
  removed: 'Sold out',
}

export const INFORMATION_ONLY = 'This list is for information only. It never changes what Today tells you to buy or sell.'

function pointsAdded(month: string): string {
  return `Points added: how far the stock's share of each buying scheme rose in ${formatMonthName(month)}, added up across those schemes, in percentage points (pp): 5% to 7% is 2 pp. Only schemes that held the stock the month before and bought more of its shares count.`
}

export function ConvictionList({ month }: { month: string }) {
  return (
    <>
      <p className={styles.compared}>{INFORMATION_ONLY}</p>
      <Conviction month={month} />
    </>
  )
}

function Conviction({ month }: { month: string }) {
  const reading = useFundConviction(month)
  if (reading.isPending) return <LoadingSkeleton shapes={['table']}>Loading the bought more list.</LoadingSkeleton>
  if (reading.isError) return <LoadFailed message={reading.error.message} onRetry={() => void reading.refetch()} retrying={reading.isFetching} />
  if (reading.data.kind === 'missing') {
    return <p className={styles.empty}>No scheme by scheme changes are stored for {formatMonthName(month)}, so this list cannot be shown for it.</p>
  }
  const { conviction } = reading.data
  return (
    <>
      <Compared month={conviction.month} />
      {conviction.stocks.length === 0 ? (
        <p className={styles.empty}>No stock was bought more by schemes of enough fund houses in {formatMonthName(month)}.</p>
      ) : (
        <>
          <p className={styles.compared}>{pointsAdded(conviction.month.month)}</p>
          <Stocks month={conviction.month} rows={conviction.stocks} />
        </>
      )}
      <div className={styles.note}>
        {conviction.rule.map((line) => (
          <p key={line}>{line}</p>
        ))}
      </div>
    </>
  )
}

function shortAmc(name: string): string {
  return name.replace(/ Mutual Fund$/, '')
}

function Compared({ month }: { month: ConvictionMonth }) {
  return (
    <p className={styles.compared}>
      Compared {month.schemes_compared} of {month.schemes_expected} equity schemes with {formatMonthName(month.previous_month)}.
      {month.amcs_not_compared.length > 0 && ` Not compared: ${month.amcs_not_compared.map(shortAmc).join(', ')}.`}
    </p>
  )
}

function Stocks({ month: compared, rows }: { month: ConvictionMonth; rows: readonly ConvictionRow[] }) {
  const month = compared.month
  const [open, setOpen] = useState<string | null>(null)
  const mayShow = showsPortfolio(usePortfolioAccess())
  const holdings = mayShow && rows.every((row) => row.held !== null)
  const headers = ['Rank', 'Company', 'Schemes buying more', 'Points added', 'Largest buy', 'Cut', ...(holdings ? ['You hold it'] : [])]
  return (
    <div className={styles.table}>
      <Table containerProps={{ role: 'region', 'aria-label': `Stocks funds bought more of in ${formatMonthName(month)}`, tabIndex: 0 }}>
        <TableCaption className="sr-only">Stocks funds bought more of in {formatMonthName(month)}</TableCaption>
        <TableHeader>
          <TableRow>
            {headers.map((header) => (
              <TableHead key={header} scope="col" className={['Points added', 'Cut'].includes(header) ? tableStyles.numeric : undefined}>
                {header}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <StockRows
              key={row.isin}
              row={row}
              month={month}
              previous={compared.previous_month}
              holdings={holdings}
              span={headers.length}
              open={open === row.isin}
              onToggle={() => setOpen(open === row.isin ? null : row.isin)}
            />
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function StockRows({
  row,
  month,
  previous,
  holdings,
  span,
  open,
  onToggle,
}: {
  row: ConvictionRow
  month: string
  previous: string
  holdings: boolean
  span: number
  open: boolean
  onToggle: () => void
}) {
  const detailId = useId()
  const largest = row.largest
  return (
    <Fragment>
      <TableRow>
        <TableCell>
          <strong className={styles.rank}>{row.rank}</strong>
        </TableCell>
        <TableCell>
          <button type="button" className={styles.opener} aria-expanded={open} aria-controls={detailId} onClick={onToggle}>
            <ChevronDown size={16} aria-hidden className={styles.openerIcon} />
            <span className={styles.company}>{row.name}</span>
          </button>
        </TableCell>
        <TableCell>
          {row.buying_schemes} of {row.holders} holders
          <span className={styles.sub}>
            {row.buying_amcs} fund houses{row.sectoral_buying > 0 ? `, ${row.sectoral_buying} sectoral or thematic` : ''}
          </span>
          {row.longest_streak && (
            <span className={styles.sub}>
              {row.repeat_buying} also bought more in {formatMonthName(previous, { year: false })}, longest run{' '}
              {formatMonthsRunning(row.longest_streak).toLowerCase()} months
            </span>
          )}
        </TableCell>
        <TableCell className={`${tableStyles.numeric} tabular`}>{figure(formatPoints(row.rise_pct))}</TableCell>
        <TableCell>
          {largest.scheme}, {formatPercent(largest.previous_weight_pct)} to {formatPercent(largest.weight_pct)}
        </TableCell>
        <TableCell className={`${tableStyles.numeric} tabular`}>{figure(row.cut)}</TableCell>
        {holdings && <TableCell>{row.held ? 'Yes' : 'No'}</TableCell>}
      </TableRow>
      {open && (
        <TableRow id={detailId}>
          <TableCell colSpan={span} className={styles.detail}>
            <Schemes isin={row.isin} name={row.name} month={month} />
          </TableCell>
        </TableRow>
      )}
    </Fragment>
  )
}

function figure(value: ReactNode) {
  return <span className={styles.figure}>{value}</span>
}

const SCHEME_COLUMNS: Column<ConvictionScheme>[] = [
  {
    id: 'scheme',
    header: 'Scheme',
    cell: (row) => (
      <>
        <span className={styles.company}>{row.scheme}</span>
        <span className={styles.sub}>
          {shortAmc(row.amc)} · {row.category}
        </span>
      </>
    ),
  },
  { id: 'status', header: 'What it did', cell: (row) => (row.conviction ? <strong>{STATUS[row.status]}</strong> : STATUS[row.status]) },
  { id: 'before', header: 'Before', numeric: true, cell: (row) => figure(formatPercent(row.previous_weight_pct)) },
  { id: 'after', header: 'After', numeric: true, cell: (row) => figure(formatPercent(row.weight_pct)) },
  { id: 'rise', header: 'Points', numeric: true, cell: (row) => figure(formatPoints(row.weight_change_pct)) },
  { id: 'shares', header: 'Shares', numeric: true, cell: (row) => figure(formatPercent(row.shares_change_pct, { signed: true, decimals: 1 })) },
  { id: 'running', header: 'Months running', numeric: true, cell: (row) => figure(formatMonthsRunning(row.streak)) },
]

function Schemes({ isin, name, month }: { isin: string; name: string; month: string }) {
  const reading = useConvictionStock(isin, month)
  if (reading.isPending) return <LoadingSkeleton shapes={['table']}>Loading the schemes that hold {name}.</LoadingSkeleton>
  if (reading.isError) return <LoadFailed message={reading.error.message} onRetry={() => void reading.refetch()} retrying={reading.isFetching} />
  const bought = reading.data.schemes.filter((row) => row.conviction).length
  return (
    <DataTable
      caption={`${bought} of ${reading.data.schemes.length} compared schemes that hold ${name} bought more`}
      columns={SCHEME_COLUMNS}
      rows={reading.data.schemes}
      rowKey={(row) => `${row.category}|${row.scheme}`}
    />
  )
}
