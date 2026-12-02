import { Printer, RefreshCw } from 'lucide-react'
import Big from 'big.js'
import { useId, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useIsFetching } from '@tanstack/react-query'
import { useRunsForward, type RunsForward, type RunWindow } from '../api/journal'
import { useSectorBacktest, type Backtest, type BacktestHorizon, type BacktestYear } from '../api/sectors'
import { useTrendCalm, type TrendCalm, type TrendCalmRecord } from '../api/trendcalm'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LineChart } from '../components/LineChart'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { NativeSelect } from '../components/ui/native-select'
import {
  formatExact,
  formatIstDate,
  formatIstDateTime,
  formatIstMonth,
  formatPercent,
  formatRupees,
} from '../lib/format'
import { restatedLine } from './trendCalmSentences'
import { FundEvidence } from './FundEvidence'
import styles from './BacktestingScreen.module.css'

interface Method {
  name: string
  path: string
  selection: string
  output: string
  cadence: string
  evidence: string
}

const METHODS: readonly Method[] = [
  {
    name: 'Fund picks',
    path: '/picks',
    cadence: 'Monthly disclosure',
    selection: 'Rank stocks by their combined weight in diversified equity funds. Select the top 25.',
    output: 'A portfolio target for each stock, capped at 10%. Today uses these targets for the monthly plan.',
    evidence: 'One-month price return at target weights, compared with the Nifty 50.',
  },
  {
    name: 'Trend 20',
    path: '/trend-20',
    cadence: 'May and November',
    selection: 'Rank the 200 most traded eligible stocks by their 6- and 12-month returns relative to volatility.',
    output: '20 equal slots. Retention and sector rules decide which stocks stay or enter.',
    evidence: 'A whole-share portfolio replay with drawdowns, charges, tax and two benchmarks.',
  },
  {
    name: 'Bought more',
    path: '/picks?list=conviction',
    cadence: 'Monthly disclosure',
    selection:
      'Find existing holdings where schemes from at least three fund houses bought shares and increased their allocation.',
    output: 'Up to 25 stocks ranked by allocation increases. The list informs research.',
    evidence: 'An experimental equal-weight basket over the same month as Fund picks.',
  },
  {
    name: 'Sector model',
    path: '/sectors',
    cadence: 'Monthly research run',
    selection: 'Combine available factor scores to rank sectors. Compare the highest and lowest thirds.',
    output: 'Sector priorities for researching companies and building a proposed allocation.',
    evidence: 'Three- and six-month return spreads, from historical and forward tests.',
  },
]

function percent(value: string | null): ReactNode {
  return value === null ? 'Not available' : <Change kind="percent" value={value} />
}

function points(value: string | null): ReactNode {
  return value === null ? 'Not available' : <Change kind="points" value={value} />
}

function labelled<Row>(columns: readonly Column<Row>[]): Column<Row>[] {
  return columns.map((column) => ({
    ...column,
    cell: (row) => (
      <>
        <span className={styles.mobileLabel}>{column.header}</span>
        {column.cell(row)}
      </>
    ),
  }))
}

function ReadFailure({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className={styles.failure} role="alert">
      <p>{message} This section’s figures are withheld until a successful read.</p>
      <Button onClick={retry} className={styles.noPrint}>
        <RefreshCw size={16} aria-hidden />
        Try again
      </Button>
    </div>
  )
}

function Note({ children }: { children: ReactNode }) {
  return (
    <div className={styles.caution} role="note">
      {children}
    </div>
  )
}

export function BacktestingScreen() {
  const pendingReads = useIsFetching()
  const [openedOn] = useState(() => formatIstDate(new Date().toISOString()))
  return (
    <article className={styles.report} data-backtesting-report>
      <Page>
        <PageHeader
          title="Backtesting"
          description="How the stock lists and sector research work, what their stored records show, and how much the evidence can support."
          actions={
            <Button className={styles.noPrint} disabled={pendingReads > 0} onClick={() => window.print()}>
              <Printer size={16} aria-hidden />
              Print / Save PDF
            </Button>
          }
          meta={
            <span className={styles.hint}>AlphaPulse research report · {openedOn} · Portfolio details excluded</span>
          }
        />
        <Note>
          Trend 20 measures annual portfolio growth after trading costs and tax. The fund lists measure one-month stock
          returns before costs. The sector model measures how far the highest-ranked sectors finished ahead of the
          lowest.
        </Note>
        <nav className={`${styles.contents} ${styles.noPrint}`} aria-label="Report sections">
          <a href="#method-comparison">Compare methods</a>
          <a href="#fund-evidence">Fund evidence</a>
          <a href="#trend-evidence">Trend 20 record</a>
          <a href="#sector-evidence">Sector replay</a>
          <a href="#forward-evidence">Forward outcomes</a>
        </nav>
        <section id="method-comparison" className={styles.anchor}>
          <Card title="Method comparison">
            <DataTable
              caption="Comparison of investment and research methods"
              rows={METHODS}
              rowKey={(row) => row.name}
              stacked
              columns={labelled<Method>([
                {
                  id: 'name',
                  header: 'Method',
                  cell: (row) => (
                    <>
                      <Link to={row.path} className={styles.methodName}>
                        {row.name}
                      </Link>
                      <span className={styles.cellDetail}>{row.cadence}</span>
                    </>
                  ),
                },
                { id: 'selection', header: 'Inputs and selection', cell: (row) => row.selection },
                { id: 'output', header: 'Output & use', cell: (row) => row.output },
                { id: 'evidence', header: 'Evidence & limit', cell: (row) => row.evidence },
              ])}
            />
          </Card>
        </section>
        <section id="fund-evidence" className={styles.anchor}>
          <FundEvidence />
        </section>
        <section id="trend-evidence" className={styles.anchor}>
          <TrendEvidence />
        </section>
        <section id="sector-evidence" className={styles.anchor}>
          <SectorEvidence />
        </section>
        <section id="forward-evidence" className={styles.anchor}>
          <ForwardEvidence />
        </section>
        <SupportingTools />
      </Page>
    </article>
  )
}

function TrendEvidence() {
  const query = useTrendCalm()
  return (
    <Card
      title="Trend 20 · portfolio replay"
      description="The app’s stored record, with its own period definitions, transaction charges and tax assumptions."
      actions={
        <Button className={styles.noPrint} disabled={query.isFetching} onClick={() => void query.refetch()}>
          <RefreshCw size={16} aria-hidden />
          {query.isFetching ? 'Reading record…' : 'Refresh record'}
        </Button>
      }
    >
      {query.isPending ? (
        <LoadingSkeleton shapes={['chart', 'summary']}>Loading the stored Trend 20 record.</LoadingSkeleton>
      ) : query.isError ? (
        <ReadFailure message={query.error.message} retry={() => void query.refetch()} />
      ) : query.data.kind === 'missing' ? (
        <EmptyState compact title="No Trend 20 record yet">
          <p>{query.data.detail}</p>
        </EmptyState>
      ) : (
        <TrendRecord page={query.data.page} />
      )}
    </Card>
  )
}

function TrendRecord({ page }: { page: TrendCalm }) {
  const id = useId()
  const { record } = page
  const whole = record.periods.find((period) => period.key === 'whole')
  const fiveYears = record.starts.find((start) => start.years === 5)
  const timings = [...record.month_pairs].sort((left, right) => new Big(left.marked).cmp(right.marked))
  const lowestTiming = timings[0]
  const highestTiming = timings.at(-1)
  const periodColumns: Column<TrendCalmRecord['periods'][number]>[] = [
    {
      id: 'period',
      header: 'Period',
      cell: (row) => (
        <>
          {row.key === 'whole' && (
            <strong>
              Whole period
              <br />
            </strong>
          )}
          {formatIstDate(row.start)} to {formatIstDate(row.end)}
        </>
      ),
    },
    { id: 'net', header: 'Trend 20, net CAGR', numeric: true, cell: (row) => percent(row.rule) },
    { id: 'gross', header: 'Before charges & tax', numeric: true, cell: (row) => percent(row.gross) },
    { id: 'basket', header: 'Universe, equal weight', numeric: true, cell: (row) => percent(row.basket) },
    { id: 'nifty', header: 'Nifty 50 price index', numeric: true, cell: (row) => percent(row.nifty) },
  ]
  return (
    <>
      <p className={styles.provenance}>
        <StatusBadge status="estimated" label="Recomputed history" />
        Stored {formatIstDateTime(page.taken_at)} · {formatIstDate(record.first_trade)} to{' '}
        {formatIstDate(record.last_session)} · Model starting capital {formatRupees(record.start_amount)}
      </p>
      <Note>
        <strong>Survivorship bias is material.</strong> Only today’s Nifty 500 members are replayed through the past.
        Failed and departed companies are missing. The rule was selected after examining this history.
      </Note>
      {page.restated && <Note>{restatedLine(page.review.rule_version, page.rule_version)}</Note>}
      {whole ? (
        <div className={styles.metrics}>
          <Metric
            title="Trend 20, net CAGR"
            value={percent(whole.rule)}
            note={`Worst fall ${formatPercent(record.worst_fall.rule)}`}
          />
          <Metric
            title="Nifty 50 price index CAGR"
            value={percent(whole.nifty)}
            note={`Worst fall ${formatPercent(record.worst_fall.nifty)}`}
          />
          <Metric
            title="Universe, equal-weight CAGR"
            value={percent(whole.basket)}
            note={`Worst fall ${formatPercent(record.worst_fall.basket)} · no costs`}
          />
        </div>
      ) : (
        <p className={styles.caution}>
          The stored record has no whole-period return. No return from a shorter period is substituted.
        </p>
      )}
      <p className={styles.hint}>
        CAGR is the annualised compound return. Net returns deduct charges and tax paid along the way and value
        remaining shares at the final close. Worst fall measures the largest peak-to-trough decline over the whole
        replay.
      </p>
      <div className={styles.chart}>
        <LineChart
          summary="Month-end values of the Trend 20 replay and the Nifty 50 price index, from the same model starting capital."
          name="Trend 20, net"
          unit="rupees"
          points={record.chart.map((point) => ({ label: formatIstMonth(point.day), value: point.rule }))}
          compare={{ name: 'Nifty 50 price index', values: record.chart.map((point) => point.nifty) }}
          format={formatRupees}
        />
      </div>
      <h3 id={`${id}-periods`} className={styles.subheading}>
        Annualised returns by period
      </h3>
      <DataTable
        caption="Trend 20 returns by period"
        labelledBy={`${id}-periods`}
        columns={labelled(periodColumns)}
        rows={record.periods}
        rowKey={(row) => row.key}
        stacked
      />
      <p className={styles.hint}>
        Returns are percent a year. The equal-weight universe compares selection with owning the eligible selection
        universe equally, before costs. The Nifty 50 is a price index, not an investable fund. Dividends are absent from
        both the stocks and the index.
      </p>
      <div className={styles.twoColumns}>
        <section>
          <h3 className={styles.subheading}>Charges, tax and the final sale</h3>
          <dl className={styles.facts}>
            <div>
              <dt>Charges paid before final sale</dt>
              <dd>{formatRupees(record.charges_before_final)}</dd>
            </div>
            <div>
              <dt>Tax paid before final sale</dt>
              <dd>{formatRupees(record.tax_before_final)}</dd>
            </div>
            <div>
              <dt>Charges including final sale</dt>
              <dd>{formatRupees(record.charges_total)}</dd>
            </div>
            <div>
              <dt>Tax including final sale</dt>
              <dd>{formatRupees(record.tax_total)}</dd>
            </div>
            <div>
              <dt>Trend 20, sold and taxed CAGR</dt>
              <dd>{percent(record.sold.rule_pct)}</dd>
            </div>
            <div>
              <dt>Nifty 50, sold and taxed CAGR</dt>
              <dd>{percent(record.sold.nifty_pct)}</dd>
            </div>
            <div>
              <dt>Orders a year</dt>
              <dd>{formatExact(record.orders_a_year)}</dd>
            </div>
          </dl>
        </section>
        <section>
          <h3 className={styles.subheading}>Robustness checks</h3>
          {fiveYears && (
            <p>
              {fiveYears.count} five-year starts at reviews, with the rule ahead of the Nifty 50 after selling and tax
              in {fiveYears.ahead}. These starts overlap and are not independent tests.
            </p>
          )}
          {lowestTiming && highestTiming && (
            <p className={styles.cellDetail}>
              Across {timings.length} review-month pairs, net CAGR before liquidation ranged from{' '}
              {percent(lowestTiming.marked)} (worst fall {formatPercent(lowestTiming.worst_fall)}) to{' '}
              {percent(highestTiming.marked)} (worst fall {formatPercent(highestTiming.worst_fall)}).
            </p>
          )}
          {!fiveYears && !lowestTiming && <p>No rolling-start or alternative review-timing results are stored.</p>}
        </section>
      </div>
      <section>
        <h3 className={styles.subheading}>Current rule, from the stored response</h3>
        <ul className={styles.list}>
          {page.rule_text.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
        <dl className={styles.tools}>
          {page.constants.map((constant) => (
            <div key={constant.label}>
              <dt>{constant.label}</dt>
              <dd>{constant.value}</dd>
            </div>
          ))}
        </dl>
        <p className={styles.hint}>
          Current rule version {page.rule_version}. Published review version {page.review.rule_version}.
        </p>
      </section>
      <section>
        <h3 className={styles.subheading}>What this replay cannot establish</h3>
        <ul className={styles.list}>
          {page.caveats.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>
      <p className={styles.hint}>
        Read the full annual, rolling-start and review-timing record on <Link to="/trend-20">Trend 20</Link>. Trend &
        Calm held 10 stocks in each group before Trend 20 replaced it.
      </p>
    </>
  )
}

function Metric({ title, value, note }: { title: string; value: ReactNode; note: string }) {
  return (
    <div className={styles.metric}>
      <h3>{title}</h3>
      <div className={styles.metricValue}>{value}</div>
      <p>{note}</p>
    </div>
  )
}

function SectorEvidence() {
  const query = useSectorBacktest()
  return (
    <Card
      title="Sector model · historical ranking replay"
      description="Did the top third of sectors beat the bottom third over the following 3 and 6 months? This measures ranking discrimination, not a portfolio return."
      actions={
        <Button className={styles.noPrint} disabled={query.isFetching} onClick={() => void query.refetch()}>
          <RefreshCw size={16} aria-hidden />
          {query.isFetching ? 'Reading replay…' : 'Refresh replay'}
        </Button>
      }
    >
      {query.isPending ? (
        <LoadingSkeleton shapes={['table']}>Loading the sector replay.</LoadingSkeleton>
      ) : query.isError ? (
        <ReadFailure message={query.error.message} retry={() => void query.refetch()} />
      ) : query.data === null ? (
        <EmptyState compact title="No sector replay stored">
          <p>The replay runs monthly after the research run. Its absence does not imply a zero return.</p>
        </EmptyState>
      ) : (
        <SectorRecord record={query.data} />
      )}
    </Card>
  )
}

function SectorRecord({ record }: { record: Backtest }) {
  const [chosen, setChosen] = useState<string>('')
  const id = useId()
  const selected = record.summary.find((item) => String(item.months) === chosen) ?? record.summary[0]
  return (
    <>
      <p className={styles.provenance}>
        <StatusBadge status="estimated" label="Historical replay" />
        Stored {formatIstDateTime(record.taken_at)} · {record.by_schedule ? 'Monthly schedule' : 'Taken by hand'} ·{' '}
        {formatIstMonth(record.first_month)} to {formatIstMonth(record.last_month)}
      </p>
      <DataTable
        caption="Sector replay by holding horizon"
        rows={record.summary}
        rowKey={(row) => String(row.months)}
        stacked
        columns={labelled<BacktestHorizon>([
          { id: 'horizon', header: 'Horizon', cell: (row) => `${row.months} months` },
          { id: 'mean', header: 'Mean top − bottom', numeric: true, cell: (row) => points(row.overall.mean_spread) },
          { id: 'median', header: 'Median spread', numeric: true, cell: (row) => points(row.overall.median_spread) },
          {
            id: 'hit',
            header: 'Hit rate',
            numeric: true,
            cell: (row) => (
              <>
                {formatPercent(row.overall.hit_rate)}
                <span className={styles.cellDetail}>
                  {row.overall.hits} of {row.overall.months} tested months
                </span>
              </>
            ),
          },
          {
            id: 'benchmark',
            header: 'Mean top − Nifty 500',
            numeric: true,
            cell: (row) => points(row.overall.mean_top_less_nifty),
          },
        ])}
        empty={<p>No horizon has been calculated in this replay.</p>}
      />
      <Note>
        Spread is the top third’s return minus the bottom third’s, in percentage points over the stated horizon. A hit
        is a positive spread, not necessarily a profit. Adjacent monthly windows share most of their prices, so hits can
        cluster. There is no tradeable long-short portfolio or cost deduction here.
      </Note>
      {selected && (
        <>
          <label className={`${styles.select} ${styles.noPrint}`} htmlFor={`${id}-horizon`}>
            Annual detail horizon
            <NativeSelect
              id={`${id}-horizon`}
              value={String(selected.months)}
              onChange={(event) => setChosen(event.target.value)}
            >
              {record.summary.map((horizon) => (
                <option key={horizon.months} value={String(horizon.months)}>
                  {horizon.months} months
                </option>
              ))}
            </NativeSelect>
          </label>
          <p className={`${styles.hint} ${styles.noPrint}`} aria-live="polite">
            Showing {selected.months}-month windows. The PDF includes every horizon.
          </p>
          {record.summary.map((horizon) => (
            <section
              key={horizon.months}
              className={
                horizon.months === selected.months ? styles.horizon : `${styles.horizon} ${styles.otherHorizon}`
              }
            >
              <h3 className={styles.subheading}>{horizon.months}-month windows, by starting year</h3>
              <DataTable
                caption={`Sector replay ${horizon.months}-month windows by starting year`}
                rows={horizon.by_year}
                rowKey={(row) => String(row.year)}
                stacked
                columns={labelled<BacktestYear>([
                  { id: 'year', header: 'Starting year', cell: (row) => row.year },
                  { id: 'mean', header: 'Mean spread', numeric: true, cell: (row) => points(row.mean_spread) },
                  {
                    id: 'hit',
                    header: 'Hit rate',
                    numeric: true,
                    cell: (row) => (
                      <>
                        {formatPercent(row.hit_rate)} ({row.hits} of {row.months})
                      </>
                    ),
                  },
                  {
                    id: 'nifty',
                    header: 'Mean top − Nifty 500',
                    numeric: true,
                    cell: (row) => points(row.mean_top_less_nifty),
                  },
                ])}
                empty={<p>No starting year has a tested window.</p>}
              />
            </section>
          ))}
        </>
      )}
      <section>
        <h3 className={styles.subheading}>Scope and known biases</h3>
        <ul className={styles.list}>
          <li>
            Each historical month uses today’s {record.members} Nifty 500 members and current sector assignments. Failed
            or removed stocks are absent.
          </li>
          <li>
            {record.cap_list_period_end
              ? `Sector weights use share counts implied by the AMFI market-cap list for the six months ended ${formatIstDate(record.cap_list_period_end)}, across every historical month. ${record.members_with_units} members have usable counts.`
              : 'No AMFI market-cap list was available to construct sector return weights.'}
          </li>
          <li>
            Annual statements are assumed available 2 months after their year ends. Actual filing dates are not
            reconstructed. No transaction charges or tax are deducted.
          </li>
          <li>
            Factors read at positive weight:{' '}
            {record.factors.map((factor) => `${factor.name} (${formatExact(factor.weight)})`).join(', ') || 'none'}.
            Early months may rank on fewer factors when data is absent.
          </li>
          <li>
            Zero-weight factors: {record.unweighed.map((factor) => factor.name).join(', ') || 'none'}. Macro tailwind
            and activity acceleration can only be judged from stored forward runs. Foreign flows is not built.
          </li>
        </ul>
        <p className={styles.hint}>
          {record.thirds} Method versions: {record.method}, {record.scoring_method}, {record.reader_methods.join(', ')}.
        </p>
      </section>
    </>
  )
}

function ForwardEvidence() {
  const query = useRunsForward()
  return (
    <Card
      title="Sector model · recorded forward outcomes"
      description="Rankings actually stored at the time, then judged from subsequent prices. Kept separate from the rebuilt historical replay and from personal decisions."
      actions={
        <Button className={styles.noPrint} disabled={query.isFetching} onClick={() => void query.refetch()}>
          <RefreshCw size={16} aria-hidden />
          {query.isFetching ? 'Reading outcomes…' : 'Refresh outcomes'}
        </Button>
      }
    >
      {query.isPending ? (
        <LoadingSkeleton shapes={['table']}>Loading the recorded research runs.</LoadingSkeleton>
      ) : query.isError ? (
        <ReadFailure message={query.error.message} retry={() => void query.refetch()} />
      ) : !query.data || query.data.runs.length === 0 ? (
        <EmptyState compact title="No recorded research runs">
          <p>A stored run begins a forward test. Outcomes appear only after its holding window has passed.</p>
        </EmptyState>
      ) : (
        <ForwardRecord record={query.data} />
      )}
    </Card>
  )
}

function ForwardRecord({ record }: { record: RunsForward }) {
  const rows = record.runs.flatMap((run) => run.windows.map((window) => ({ run, window })))
  return (
    <>
      {record.first_due && (
        <Note>No run has matured yet. The first window ends on {formatIstDate(record.first_due)}.</Note>
      )}
      <div className={styles.twoColumns}>
        {record.summary.map((summary) => (
          <section key={summary.months} className={styles.forwardSummary}>
            <h3 className={styles.subheading}>{summary.months}-month outcomes</h3>
            <p>{summary.matured} runs matured.</p>
            {summary.stats === null ? (
              <p className={styles.hint}>
                Summary withheld until {record.min_runs} runs mature. This sample cannot yet support a conclusion about
                the model.
              </p>
            ) : (
              <dl className={styles.facts}>
                <div>
                  <dt>Tested runs</dt>
                  <dd>{summary.stats.runs}</dd>
                </div>
                <div>
                  <dt>Hit rate</dt>
                  <dd>
                    {formatPercent(summary.stats.hit_rate)} ({summary.stats.hits} hits)
                  </dd>
                </div>
                <div>
                  <dt>Mean spread</dt>
                  <dd>{points(summary.stats.mean_spread)}</dd>
                </div>
                <div>
                  <dt>Median spread</dt>
                  <dd>{points(summary.stats.median_spread)}</dd>
                </div>
                <div>
                  <dt>Mean top less Nifty 500</dt>
                  <dd>{points(summary.stats.mean_top_less_nifty)}</dd>
                </div>
              </dl>
            )}
          </section>
        ))}
      </div>
      <p className={styles.hint}>
        {record.thirds} Runs close together share their holding windows. Even forward results are not independent trials
        or portfolio returns.
      </p>
      <DataTable
        caption="Recorded forward research runs and subsequent outcomes"
        rows={rows}
        rowKey={(row) => `${row.run.id}-${row.window.months}`}
        stacked
        columns={labelled<(typeof rows)[number]>([
          {
            id: 'run',
            header: 'Stored run',
            cell: ({ run }) => (
              <>
                <strong>{formatIstDateTime(run.taken_at)}</strong>
                <span className={styles.cellDetail}>
                  Price date {formatIstDate(run.day)} · {run.sectors_with_composite} ranked sectors
                </span>
                <span className={styles.cellDetail}>
                  {run.factors
                    .map(
                      (factor) => `${factor.name} ${formatExact(factor.weight)}${factor.scored ? '' : ' (no score)'}`,
                    )
                    .join(', ') || 'No factors weighed'}
                </span>
              </>
            ),
          },
          {
            id: 'window',
            header: 'Window & status',
            cell: ({ window }) => (
              <>
                {window.months} months, to {formatIstDate(window.day)}
                <span className={styles.cellDetail}>{windowStatus(window)}</span>
              </>
            ),
          },
          {
            id: 'top',
            header: 'Top third',
            numeric: true,
            cell: ({ window }) => (window.matured ? percent(window.top_return) : 'Pending'),
          },
          {
            id: 'bottom',
            header: 'Bottom third',
            numeric: true,
            cell: ({ window }) => (window.matured ? percent(window.bottom_return) : 'Pending'),
          },
          {
            id: 'spread',
            header: 'Spread',
            numeric: true,
            cell: ({ window }) => (window.matured ? points(window.spread) : 'Pending'),
          },
          {
            id: 'nifty',
            header: 'Nifty 500',
            numeric: true,
            cell: ({ window }) => (window.matured ? percent(window.nifty_return) : 'Pending'),
          },
        ])}
      />
      <p className={styles.hint}>
        Source: recorded research runs, judged from currently stored closes. The report reads no personal journal
        entries, approvals or portfolio outcomes. Corrections to prices can change these outcomes.
      </p>
    </>
  )
}

function windowStatus(window: RunWindow): string {
  if (!window.matured) return 'Awaiting the holding window'
  if (window.spread === null) return `Matured, not tested · ${window.sectors ?? 0} sectors with usable data`
  return `Tested · ${window.third ?? 0} sectors in each third`
}

function SupportingTools() {
  return (
    <Card title="Where the other tools fit" description="How research and portfolio tools use the strategy outputs.">
      <dl className={styles.tools}>
        <div>
          <dt>
            <Link to="/funds">Fund explorer</Link>
          </dt>
          <dd>
            Compares schemes’ costs and rolling NAV returns. A scheme’s own history is not the history of the Fund picks
            stock list.
          </dd>
        </div>
        <div>
          <dt>
            <Link to="/screen">Company screen</Link>
          </dt>
          <dd>
            Narrows companies using relative fundamentals and sector context. Passing a screen is a research filter, not
            an entry-and-exit rule.
          </dd>
        </div>
        <div>
          <dt>
            <Link to="/dossier">Dossier</Link>
          </dt>
          <dd>
            Examines one company, its peers, valuation assumptions, warning signs and reports. It supports judgement
            about a candidate.
          </dd>
        </div>
        <div>
          <dt>
            <Link to="/candidates">Portfolio proposal</Link>
          </dt>
          <dd>
            On Candidates, the proposal turns the research scores and settings into portfolio weights. Performance for
            the complete allocation has not been tested.
          </dd>
        </div>
        <div>
          <dt>Personal action tools</dt>
          <dd>
            Today, Trend 20 Today, Portfolio, the tax desk and personal journal use the private book to size or track
            decisions. None of that personal information is included here.
          </dd>
        </div>
        <div>
          <dt>Retired Trend & Calm</dt>
          <dd>The earlier mixed rule is historical context. Trend 20 replaced it.</dd>
        </div>
      </dl>
    </Card>
  )
}
