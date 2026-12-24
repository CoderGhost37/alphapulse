import Big from 'big.js'
import { useId, type ReactNode } from 'react'
import { useQueryClient, type QueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { useFundBacktest, type FundBacktestMonth, type FundSelectionResult } from '../api/backtesting'
import { useFundConviction, useFundPicks, type ConvictionRow, type FundPick } from '../api/picks'
import { useResearchRun, useResearchRuns, useSectorBacktest, type SectorScore } from '../api/sectors'
import { PORTFOLIO_LOCKED } from '../api/client'
import { TODAY, TodayReadFailed, useClosing, useToday, type DayWaiting, type Today, type TodayBuy, type TodayDay, type TodaySale } from '../api/today'
import { TREND20, useTrendCalm, type RuleKey, type TrendCalm, type TrendCalmMember } from '../api/trendcalm'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LineChart } from '../components/LineChart'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { formatIstDate, formatIstDateTime, formatIstMonth, formatMonthName, formatPercent, formatPoints, formatRupees, formatZ } from '../lib/format'
import { STAGES } from './stageLabels'
import {
  BOUGHT_MORE,
  DAILY_BACKTEST,
  DAILY_BACKTEST_LIMITS,
  DAILY_CALLS,
  FUND_PICKS,
  HUB,
  MIDCAP_TREND_20,
  SECTOR_MODEL,
  TREND_20,
  aheadLine,
  fundRecord,
  testedMonths,
  yearsAheadLine,
  type Strategy,
} from './strategySentences'
import { VERB_TAG, WORDS, amountLine, dataLine, headline, isTodays, ordersHeading, sharesLine, staleLine, todaysOrders, waitingText } from './todaySentences'
import { restatedLine } from './trendCalmSentences'
import styles from './StrategiesScreen.module.css'

/** A query's three states before its data: loading, failed with a retry, or read. */
interface Read<T> {
  isError: boolean
  isFetching: boolean
  error: Error | null
  data: T | undefined
  refetch: () => unknown
}

/** The last good reading stays on screen under a failed refresh, with the failure above it. */
function Reading<T>({ query, loading, children }: { query: Read<T>; loading: string; children: (data: T) => ReactNode }) {
  const failed = query.isError ? (
    <LoadFailed message={query.error?.message ?? 'It could not be read.'} onRetry={() => void query.refetch()} retrying={query.isFetching} />
  ) : null
  if (query.data === undefined) return failed ?? <LoadingSkeleton shapes={['summary', 'table']}>{loading}</LoadingSkeleton>
  return (
    <>
      {failed}
      {children(query.data)}
    </>
  )
}

/** Each cell names its column too, shown only where a stacked table hides its header row. */
function labelled<Row>(columns: readonly Column<Row>[]): Column<Row>[] {
  return columns.map((column, index) => ({
    ...column,
    // The first column names the row, so it needs no label.
    cell: index === 0 ? column.cell : (row: Row) => (
      <>
        <span className={styles.cellLabel}>{column.header}: </span>
        {column.cell(row)}
      </>
    ),
  }))
}

/** One strategy's tab: what it does, then its live signals beside its backtest results. */
function StrategyTab({ strategy, live, backtest }: { strategy: Strategy; live: ReactNode; backtest: ReactNode }) {
  return (
    <Page>
      <PageHeader
        title={strategy.name}
        description={strategy.selection}
        meta={
          <span className={styles.meta}>
            {strategy.cadence} · {strategy.output}
          </span>
        }
        actions={
          <span className={styles.links}>
            <Link to={strategy.path}>{HUB.fullPage(strategy)}</Link>
            <Link to="/backtesting">{HUB.report}</Link>
          </span>
        }
      />
      <div className={styles.columns}>
        <Card title={HUB.live}>{live}</Card>
        <Card title={HUB.backtest} description={strategy.evidence}>
          {backtest}
        </Card>
      </div>
    </Page>
  )
}

function Metric({ title, value, note }: { title: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className={styles.metric}>
      <h3>{title}</h3>
      <p className={styles.metricValue}>{value}</p>
      {note && <p className={styles.small}>{note}</p>}
    </div>
  )
}

function pct(value: string | null, decimals = 2): ReactNode {
  return value === null ? 'Not available' : <Change kind="percent" value={value} decimals={decimals} />
}

// Trend 20 and Midcap Trend 20

export function Trend20Strategy() {
  return <TrendStrategy rule={TREND20} strategy={TREND_20} />
}

export function MidcapStrategy() {
  return <TrendStrategy rule="midcap20" strategy={MIDCAP_TREND_20} />
}

function TrendStrategy({ rule, strategy }: { rule: RuleKey; strategy: Strategy }) {
  const query = useTrendCalm(rule)
  const body = (show: (page: TrendCalm) => ReactNode) => (
    <Reading query={query} loading={`Loading ${strategy.name}.`}>
      {(reading) =>
        reading.kind === 'missing' ? (
          <EmptyState compact title={`No ${strategy.name} run yet`}>
            <p>{reading.detail}</p>
          </EmptyState>
        ) : (
          show(reading.page)
        )
      }
    </Reading>
  )
  return <StrategyTab strategy={strategy} live={body((page) => <TrendLive page={page} />)} backtest={body((page) => <TrendRecord page={page} />)} />
}

function TrendLive({ page }: { page: TrendCalm }) {
  const columns: Column<TrendCalmMember>[] = [
    {
      id: 'stock',
      header: 'Stock',
      cell: (row) => (
        <>
          {row.name} <span className={styles.small}>{row.symbol}</span>
        </>
      ),
    },
    { id: 'rank', header: 'Trend rank', numeric: true, cell: (row) => (row.rank === null ? '–' : String(row.rank)) },
    { id: 'sector', header: 'Sector', cell: (row) => row.sector_name ?? '–' },
    { id: 'since', header: 'Since', cell: (row) => formatIstDate(row.since) },
  ]
  const ordered = [...page.members].sort((a, b) => (a.rank ?? Infinity) - (b.rank ?? Infinity) || a.since.localeCompare(b.since))
  return (
    <div className={styles.stack}>
      <p>
        The {page.members.length} from the review of <strong>{formatIstDate(page.review.trade_date)}</strong>, out of the {page.pool.words}. Next review{' '}
        {formatIstDate(page.next_review.trade_date)}.
      </p>
      {page.waiting && !(page.review.open && page.waiting.trade_date === page.review.trade_date) && (
        <p className={styles.note} role="note">
          The review of {formatIstDate(page.waiting.trade_date)} waits for the closes of {formatIstDate(page.waiting.prices_of)}.
        </p>
      )}
      {page.review.open && (
        <p className={styles.note} role="note">
          This review trades on {formatIstDate(page.review.trade_date)}; its entry prices come with that session’s closes.
        </p>
      )}
      {page.restated && (
        <p className={styles.note} role="note">
          {restatedLine(page.review.rule_version, page.rule_version)}
        </p>
      )}
      {page.entrants.length > 0 && (
        <p>
          <strong>In at this review:</strong> {page.entrants.map((stock) => stock.name).join(', ')}.
        </p>
      )}
      {page.leavers.length > 0 && (
        <p>
          <strong>Out at this review:</strong> {page.leavers.map((stock) => stock.name).join(', ')}.
        </p>
      )}
      <DataTable caption={`${page.name}'s stocks`} columns={labelled(columns)} rows={ordered} rowKey={(row) => row.isin} stacked />
    </div>
  )
}

function TrendRecord({ page }: { page: TrendCalm }) {
  const { record } = page
  const whole = record.periods.find((period) => period.key === 'whole')
  return (
    <div className={styles.stack}>
      <p className={styles.provenance}>
        <StatusBadge status="estimated" label="Recomputed history" />
        {formatIstDate(record.first_trade)} to {formatIstDate(record.last_session)} from {formatRupees(record.start_amount)}, stored {formatIstDateTime(page.taken_at)}
      </p>
      {whole ? (
        <div className={styles.metrics}>
          <Metric title="Rule, after charges and tax" value={<>{pct(whole.rule)} a year</>} note={`Worst fall ${formatPercent(record.worst_fall.rule, { decimals: 1 })}`} />
          <Metric title="Nifty 50 index" value={<>{pct(whole.nifty)} a year</>} note={`Worst fall ${formatPercent(record.worst_fall.nifty, { decimals: 1 })}`} />
          <Metric title="Universe, equal parts, no costs" value={<>{pct(whole.basket)} a year</>} note={`Worst fall ${formatPercent(record.worst_fall.basket, { decimals: 1 })}`} />
        </div>
      ) : (
        <p className={styles.note}>The stored record has no whole-period return, so no headline figure is shown.</p>
      )}
      <p>{yearsAheadLine(page.name, record.years_ahead, record.calendar_years.length)}</p>
      <p>
        Sold and taxed on the last day, {formatRupees(record.start_amount)} became {formatRupees(record.sold.rule)} ({pct(record.sold.rule_pct)} a year), against{' '}
        {formatRupees(record.sold.nifty)} in the Nifty 50. About {record.orders_a_year} orders a year.
      </p>
      {page.notes.record && <p>{page.notes.record}</p>}
      {page.notes.fall && <p>{page.notes.fall}</p>}
      <LineChart
        summary={`${page.name}'s replay and the Nifty 50 from ${formatIstDate(record.first_trade)}, month by month.`}
        name={page.name}
        unit="rupees"
        points={record.chart.map((point) => ({ label: formatIstMonth(point.day), value: point.rule }))}
        compare={{ name: 'Nifty 50', values: record.chart.map((point) => point.nifty) }}
        format={formatRupees}
      />
      <section aria-label="What this record cannot tell you">
        <ul className={styles.caveats}>
          {page.caveats.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>
    </div>
  )
}

// Fund picks and Bought more: the monthly lists from fund disclosures

export function FundPicksStrategy() {
  const query = useFundPicks(null)
  return (
    <StrategyTab
      strategy={FUND_PICKS}
      live={
        <Reading query={query} loading="Loading the fund list.">
          {(reading) =>
            reading.kind === 'missing' ? (
              <EmptyState compact title="No fund list yet">
                <p>{reading.detail}</p>
              </EmptyState>
            ) : (
              <PicksLive picks={reading.picks.picks} month={reading.picks.month.month} entered={reading.picks.entered.map((m) => m.name)} left={reading.picks.left.map((m) => m.name)} />
            )
          }
        </Reading>
      }
      backtest={<FundBacktest name={FUND_PICKS.name} pick={(month) => month.picks} />}
    />
  )
}

function PicksLive({ picks, month, entered, left }: { picks: readonly FundPick[]; month: string; entered: string[]; left: string[] }) {
  const columns: Column<FundPick>[] = [
    {
      id: 'stock',
      header: 'Stock',
      cell: (row) => (
        <>
          {row.name} <span className={styles.small}>{row.symbol}</span>
        </>
      ),
    },
    { id: 'rank', header: 'Rank', numeric: true, cell: (row) => String(row.rank) },
    { id: 'weight', header: 'Target weight', numeric: true, cell: (row) => formatPercent(row.target_weight_pct) },
    { id: 'funds', header: 'Funds holding it', numeric: true, cell: (row) => String(row.standing.schemes) },
  ]
  return (
    <div className={styles.stack}>
      <p>
        The top {picks.length} from the <strong>{formatMonthName(month)}</strong> disclosures.
      </p>
      {entered.length > 0 && (
        <p>
          <strong>New this month:</strong> {entered.join(', ')}.
        </p>
      )}
      {left.length > 0 && (
        <p>
          <strong>Off the list:</strong> {left.join(', ')}.
        </p>
      )}
      <DataTable caption={`${formatMonthName(month)} fund picks`} columns={labelled(columns)} rows={picks} rowKey={(row) => row.isin} stacked />
    </div>
  )
}

export function BoughtMoreStrategy() {
  const query = useFundConviction(null)
  return (
    <StrategyTab
      strategy={BOUGHT_MORE}
      live={
        <Reading query={query} loading="Loading the Bought more list.">
          {(reading) =>
            reading.kind === 'missing' ? (
              <EmptyState compact title="No Bought more list yet">
                <p>{reading.detail}</p>
              </EmptyState>
            ) : (
              <ConvictionLive rows={reading.conviction.stocks} month={reading.conviction.month.month} />
            )
          }
        </Reading>
      }
      backtest={<FundBacktest name={BOUGHT_MORE.name} pick={(month) => month.conviction} />}
    />
  )
}

function ConvictionLive({ rows, month }: { rows: readonly ConvictionRow[]; month: string }) {
  const columns: Column<ConvictionRow>[] = [
    { id: 'stock', header: 'Stock', cell: (row) => row.name },
    { id: 'rank', header: 'Rank', numeric: true, cell: (row) => String(row.rank) },
    { id: 'rise', header: 'Points added', numeric: true, cell: (row) => formatPoints(row.rise_pct) },
    { id: 'houses', header: 'Fund houses buying', numeric: true, cell: (row) => String(row.buying_amcs) },
  ]
  return (
    <div className={styles.stack}>
      <p>
        The stocks fund managers kept buying in the <strong>{formatMonthName(month)}</strong> disclosures.
      </p>
      <DataTable caption={`${formatMonthName(month)} Bought more list`} columns={labelled(columns)} rows={rows} rowKey={(row) => row.isin} stacked empty={<p>No stock met the rule this month.</p>} />
    </div>
  )
}

function FundBacktest({ name, pick }: { name: string; pick: (month: FundBacktestMonth) => FundSelectionResult }) {
  const query = useFundBacktest()
  return (
    <Reading query={query} loading="Loading the monthly tests.">
      {(data) => {
        const tested = testedMonths(data.months, pick)
        const record = fundRecord(tested)
        const stored = data.months.filter((month) => pick(month).imported_at !== null).length
        if (record === null) return <p>No disclosure month yet has a return for both {name} and the Nifty 50.</p>
        return (
          <div className={styles.stack}>
            <div className={styles.metrics}>
              <Metric title="Months ahead of the Nifty 50" value={`${record.ahead} of ${record.tested}`} />
              <Metric title="Mean lead a month" value={<Change kind="points" value={record.meanLead} />} note="Before costs" />
              <Metric title="Best disclosure month against the Nifty 50" value={formatMonthName(record.best.month)} note={<Against month={record.best} />} />
              <Metric title="Worst disclosure month against the Nifty 50" value={formatMonthName(record.worst.month)} note={<Against month={record.worst} />} />
            </div>
            <p>{aheadLine(name, record, stored)}</p>
            <DataTable
              caption={`${name} monthly tests`}
              columns={labelled<(typeof tested)[number]>([
                { id: 'month', header: 'Disclosure', cell: (row) => formatMonthName(row.month) },
                { id: 'list', header: name, numeric: true, cell: (row) => pct(row.pct) },
                { id: 'nifty', header: 'Nifty 50', numeric: true, cell: (row) => pct(row.nifty) },
              ])}
              rows={tested.toReversed()}
              rowKey={(row) => row.month}
              stacked
            />
            <ul className={styles.caveats}>
              {data.caveats.map((line) => (
                <li key={line}>{line}</li>
              ))}
              <li>{HUB.importDates}</li>
            </ul>
          </div>
        )
      }}
    </Reading>
  )
}

function Against({ month }: { month: { pct: string; nifty: string } }) {
  return (
    <>
      <Change kind="percent" value={month.pct} /> against <Change kind="percent" value={month.nifty} />
    </>
  )
}

// Daily calls: the rule Today acts on

/** The good reads of Today, and the reading cached, when it last answered 423, per query client. */
const LOCKED_AT = new WeakMap<QueryClient, { reads: number; data: Today | undefined }>()

export function DailyStrategy() {
  const query = useToday()
  const closing = useClosing(query.data)
  // A lock that ends while the tab is open leaves no cached order on screen, even before the shell
  // catches up, and none comes back on a later failure: only a successful read shows orders again.
  const client = useQueryClient()
  const reads = client.getQueryState(TODAY)?.dataUpdateCount ?? 0
  const locked = query.error instanceof TodayReadFailed && query.error.status === PORTFOLIO_LOCKED
  // Kept per query client, not in the component, so leaving the tab and coming back does not forget it.
  if (locked) LOCKED_AT.set(client, { reads, data: query.data })
  const latch = LOCKED_AT.get(client)
  // The same cached reading as at the 423: a new read, or a new cache entry after eviction, shows again.
  const hidden = locked || (latch !== undefined && reads <= latch.reads && query.data === latch.data)
  const data = hidden ? undefined : closing
  return (
    <StrategyTab
      strategy={DAILY_CALLS}
      live={
        <Reading query={{ ...query, data }} loading="Loading today’s calls.">
          {(read) =>
            read.day === null ? (
              <EmptyState compact title="No calls yet today">
                <p>{waitingText(read.waiting ?? 'not_built')}</p>
              </EmptyState>
            ) : (
              <DailyLive day={read.day} stale={!isTodays(read, query.isError)} waiting={query.isError ? null : read.waiting} closed={read.closed} />
            )
          }
        </Reading>
      }
      backtest={<DailyBacktest />}
    />
  )
}

function DailyLive({ day, stale, waiting, closed }: { day: TodayDay; stale: boolean; waiting: DayWaiting | null; closed: boolean }) {
  const orders = todaysOrders(day)
  const columns: Column<TodaySale | TodayBuy>[] = [
    { id: 'verb', header: 'Call', cell: (row) => <strong>{VERB_TAG[row.verb]}</strong> },
    { id: 'stock', header: 'Stock', cell: (row) => row.stock.symbol },
    { id: 'shares', header: 'Shares', cell: (row) => sharesLine(row) },
    { id: 'amount', header: 'Amount', numeric: true, cell: (row) => amountLine(row) },
    { id: 'state', header: 'Status', cell: (row) => progressWords(row) },
  ]
  const heading = ordersHeading(day, stale)
  const headingId = useId()
  return (
    <div className={styles.stack}>
      {stale && (
        <p className={styles.note} role="note">
          {staleLine(waiting, day.trade_date, closed)}
        </p>
      )}
      <p className={styles.headline}>{headline(day, stale)}</p>
      <p className={styles.small}>{dataLine(day)}</p>
      {orders.length > 0 && (
        <>
          <h3 id={headingId} className={styles.subheading}>
            {heading}
          </h3>
          <DataTable caption={heading} labelledBy={headingId} columns={labelled(columns)} rows={orders} rowKey={(row) => row.stock.isin} stacked />
        </>
      )}
    </div>
  )
}

function progressWords(call: TodaySale | TodayBuy): string {
  if (call.progress?.state === 'done') return WORDS.done
  if (call.progress?.state === 'partly') return WORDS.partly
  return '–'
}

function DailyBacktest() {
  const b = DAILY_BACKTEST
  return (
    <div className={styles.stack}>
      <p className={styles.provenance}>
        <StatusBadge status="estimated" label="Offline backtest" />
        {b.from} to {b.to}, on Trend 20’s pool, with costs and tax. The app does not store this backtest.
      </p>
      <div className={styles.metrics}>
        <Metric title="Daily calls, after costs and tax" value={<>{pct(b.cagr, 1)} a year</>} note={`Worst fall ${formatPercent(b.worstFall, { decimals: 0 })}`} />
        <Metric title="The rule of 23 Dec 2026, same backtest" value={<>{pct(b.previousCagr, 1)} a year</>} note={`Worst fall ${formatPercent(b.previousWorstFall, { decimals: 0 })}`} />
        <Metric title="Daily calls’ trades a year" value={String(b.tradesAYear)} note={`${formatPercent(b.longTermShare, { decimals: 0 })} of gains long-term`} />
      </div>
      <p className={styles.note} role="note">
        {DAILY_BACKTEST_LIMITS}
      </p>
    </div>
  )
}

// Sector model: sector priorities for research

export function SectorStrategy() {
  return <StrategyTab strategy={SECTOR_MODEL} live={<SectorLive />} backtest={<SectorBacktest />} />
}

function SectorLive() {
  const runs = useResearchRuns()
  const latest = runs.data?.[0]?.id ?? null
  const run = useResearchRun(latest, null)
  if (runs.isSuccess && latest === null) {
    return (
      <EmptyState compact title="No research run yet">
        <p>The monthly research run ranks the sectors. None is stored yet.</p>
      </EmptyState>
    )
  }
  const query = runs.isError ? runs : run
  return (
    <Reading query={{ ...query, data: run.data }} loading="Loading the latest research run.">
      {(data) => {
        const ranked = [...data.sectors].sort((a, b) => order(a, b))
        const columns: Column<SectorScore>[] = [
          { id: 'sector', header: 'Sector', cell: (row) => row.sector_name },
          { id: 'composite', header: 'Composite', numeric: true, cell: (row) => (row.composite === null ? 'Not scored' : formatZ(row.composite)) },
          { id: 'stage', header: 'Stage', cell: (row) => (row.stage.value === null ? '–' : STAGES[row.stage.value].name) },
        ]
        return (
          <div className={styles.stack}>
            <p>
              Sectors by composite score, from the research run of <strong>{formatIstDateTime(data.run.taken_at)}</strong>.
            </p>
            <DataTable caption="Sectors by composite" columns={labelled(columns)} rows={ranked} rowKey={(row) => row.sector_code} stacked />
          </div>
        )
      }}
    </Reading>
  )
}

/** Highest composite first; sectors without one last, by name. */
function order(a: SectorScore, b: SectorScore): number {
  if (a.composite === null || b.composite === null) {
    if (a.composite === b.composite) return a.sector_name.localeCompare(b.sector_name)
    return a.composite === null ? 1 : -1
  }
  return new Big(b.composite).cmp(a.composite)
}

function SectorBacktest() {
  const query = useSectorBacktest()
  return (
    <Reading query={query} loading="Loading the sector backtest.">
      {(backtest) =>
        backtest === null ? (
          <EmptyState compact title="No sector backtest yet">
            <p>
              Run <code>alphapulse backtest sectors</code> to take one.
            </p>
          </EmptyState>
        ) : (
          <div className={styles.stack}>
            <p className={styles.provenance}>
              <StatusBadge status="estimated" label="Recomputed history" />
              {backtest.first_month ? formatMonthName(backtest.first_month.slice(0, 7)) : 'Start unknown'} to{' '}
              {backtest.last_month ? formatMonthName(backtest.last_month.slice(0, 7)) : 'end unknown'}, taken {formatIstDateTime(backtest.taken_at)}
            </p>
            {backtest.summary.length === 0 ? (
              <p>The stored backtest has no tested window.</p>
            ) : (
              <div className={styles.metrics}>
                {backtest.summary.map((horizon) => (
                  <Metric
                    key={horizon.months}
                    title={`${horizon.months}-month windows: top third beat bottom`}
                    value={horizon.overall.hit_rate === null ? 'Not available' : `${formatPercent(horizon.overall.hit_rate)} of months`}
                    note={
                      horizon.overall.mean_spread === null
                        ? `${horizon.overall.months} months tested`
                        : (
                            <>
                              Mean spread <Change kind="points" value={horizon.overall.mean_spread} /> over {horizon.overall.months} months
                            </>
                          )
                    }
                  />
                ))}
              </div>
            )}
            <p className={styles.note} role="note">
              {HUB.sectorSurvivors}
            </p>
          </div>
        )
      }
    </Reading>
  )
}
