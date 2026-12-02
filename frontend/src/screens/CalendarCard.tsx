import { type CalendarStatus, type MarketDay, useCalendar } from '../api/system'
import { SOURCE_LABELS } from '../api/macro'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import { formatIstDate, formatIstDateTime, formatIstHours, formatIstWeekdayDate } from '../lib/format'
import styles from './SystemCards.module.css'

type HolidayList = CalendarStatus['holiday_lists'][number]

const LIST_COLUMNS: readonly Column<HolidayList>[] = [
  { id: 'year', header: 'Year', cell: (list) => <span className="tabular">{list.year}</span> },
  {
    id: 'loaded',
    header: 'Holiday list',
    cell: (list) =>
      list.loaded ? <StatusBadge status="ok" label="Loaded" /> : <StatusBadge status="stale" label="Not loaded" />,
  },
  { id: 'source', header: 'Source', cell: (list) => (list.source ? SOURCE_LABELS[list.source] : '–') },
  { id: 'fetched', header: 'Fetched', cell: (list) => formatIstDateTime(list.fetched_at) },
]

const DAY_COLUMNS: readonly Column<MarketDay>[] = [
  { id: 'day', header: 'Day', cell: (day) => formatIstWeekdayDate(day.day) },
  {
    id: 'kind',
    header: 'Kind',
    cell: (day) =>
      day.opens_at && day.closes_at ? `Special session, ${formatIstHours(day.opens_at, day.closes_at)}` : 'Holiday',
  },
  { id: 'description', header: 'Description', cell: (day) => <span className={styles.wrap}>{day.description}</span> },
  { id: 'source', header: 'Source', cell: (day) => SOURCE_LABELS[day.source] },
]

function today(status: CalendarStatus): string {
  const day = formatIstWeekdayDate(status.today)
  if (!status.is_trading_day) return `${day} is not a trading day.`
  return `${day} is a trading day. The market is ${status.market_open ? 'open' : 'closed'} now.`
}

export function CalendarCard() {
  const calendar = useCalendar()
  const status = calendar.data

  return (
    <Card
      title="Market calendar"
      description="NSE cash-market holidays and special sessions, IST. Weekdays not listed trade 09:15 to 15:30. Days are loaded by the upstox_holidays job or entered with the CLI."
    >
      {calendar.isPending && <LoadingSkeleton shapes={['table']}>Loading the calendar.</LoadingSkeleton>}
      {calendar.isError && (
        <p role="alert" className={styles.alert}>
          {calendar.error.message}
        </p>
      )}
      {status && (
        <>
          <p className={styles.note}>
            {today(status)} The next session {status.today_session ? 'is' : 'opens'}{' '}
            {formatIstWeekdayDate(status.next_session.day)},{' '}
            {formatIstHours(status.next_session.opens_at, status.next_session.closes_at)}. The previous trading day was{' '}
            {formatIstDate(status.previous_trading_day)}.
          </p>
          {status.warnings.map((warning) => (
            <p key={warning} className={styles.warning}>
              {warning}
            </p>
          ))}
          <DataTable caption="Holiday lists" columns={LIST_COLUMNS} rows={status.holiday_lists} rowKey={(list) => String(list.year)} />
          <DataTable
            caption="Holidays and special sessions"
            columns={DAY_COLUMNS}
            rows={status.days}
            rowKey={(day) => day.day}
            empty={<p className={styles.note}>No holiday or special session is stored for these years.</p>}
          />
        </>
      )}
    </Card>
  )
}
