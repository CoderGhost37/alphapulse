import { History } from 'lucide-react'
import { useId, useState } from 'react'
import {
  useSectorBacktest,
  type Backtest,
  type BacktestHorizon,
  type BacktestStats,
  type BacktestYear,
} from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { formatExact, formatIstDate, formatIstDateTime, formatIstMonth, formatPercent } from '../lib/format'
import { BacktestChart } from './BacktestChart'
import styles from './SectorBacktestCard.module.css'

function points(value: string | null) {
  return value === null ? '–' : <Change kind="points" value={value} />
}

function monthsText(count: number): string {
  return count === 1 ? '1 month' : `${count} months`
}

export function SectorBacktestCard() {
  const backtest = useSectorBacktest()
  return (
    <Card
      title="Backtest"
      description="Factors 3 to 6 rebuilt at each past month end, the sectors ranked by composite, and whether the top third beat the bottom third over the next 3 and 6 months. A sanity check of the sector model, not evidence of an edge."
    >
      {backtest.isPending && <LoadingSkeleton shapes={['chart']}>Loading the backtest.</LoadingSkeleton>}
      {backtest.isError && (
        <p role="alert" className={styles.error}>
          {backtest.error.message}
        </p>
      )}
      {backtest.data === null && (
        <EmptyState icon={History} title="No backtest yet" compact>
          <p>
            It runs monthly, after the month’s research run. To run it now: <code>alphapulse backtest sectors</code>.
          </p>
        </EmptyState>
      )}
      {backtest.data && <BacktestView backtest={backtest.data} />}
    </Card>
  )
}

function BacktestView({ backtest }: { backtest: Backtest }) {
  const [chosen, setChosen] = useState<number | null>(null)
  const switchName = useId()
  const horizons = backtest.summary
  const selected: BacktestHorizon | undefined = horizons.find((horizon) => horizon.months === chosen) ?? horizons[0]

  return (
    <>
      <p className={styles.hint}>
        Backtest of {formatIstDateTime(backtest.taken_at)}, {backtest.by_schedule ? 'on the monthly schedule' : 'taken by hand'}
        {backtest.first_month && backtest.last_month
          ? `, months from ${formatIstMonth(backtest.first_month)} to ${formatIstMonth(backtest.last_month)}.`
          : '.'}
      </p>
      <section className={styles.section} aria-label="Summary">
        <div className={styles.horizons}>
          {horizons.map((horizon) => (
            <HorizonSummary key={horizon.months} months={horizon.months} stats={horizon.overall} />
          ))}
        </div>
        <p className={styles.caution}>
          A new window starts every month, so {horizons.map((horizon) => overlapText(horizon.months)).join(' and ')}.
          Neighbouring months are not independent results, so the hit rate overstates the evidence. No t-statistic is
          given for that reason.
        </p>
      </section>
      {selected && (
        <>
          <fieldset className={styles.switch}>
            <legend className={styles.switchLegend}>Window</legend>
            <div className={styles.segments}>
              {horizons.map((horizon) => (
                <label key={horizon.months} className={styles.segment}>
                  <input
                    type="radio"
                    name={switchName}
                    value={horizon.months}
                    checked={horizon.months === selected.months}
                    onChange={() => setChosen(horizon.months)}
                  />
                  <span>{monthsText(horizon.months)}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <BacktestChart months={backtest.months} horizon={selected.months} />
          <YearTable horizon={selected} />
        </>
      )}
      <Biases backtest={backtest} />
      <FactorsRead backtest={backtest} />
      <RunDetails backtest={backtest} />
    </>
  )
}

function overlapText(months: number): string {
  return `a ${months}-month window shares ${monthsText(months - 1)} with the next`
}

function HorizonSummary({ months, stats }: { months: number; stats: BacktestStats }) {
  return (
    <div className={styles.horizon}>
      <h3 className={styles.subheading}>Over {monthsText(months)}</h3>
      <dl className={styles.stats}>
        <div>
          <dt>Months tested</dt>
          <dd className="tabular">{stats.months}</dd>
        </div>
        <div>
          <dt>Hit rate</dt>
          <dd>
            <span className="tabular">{formatPercent(stats.hit_rate)}</span>
            <span className={styles.of}>
              {stats.hits} of {stats.months} months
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
          <dt>Mean top third less Nifty 500</dt>
          <dd>{points(stats.mean_top_less_nifty)}</dd>
        </div>
      </dl>
    </div>
  )
}

function YearTable({ horizon }: { horizon: BacktestHorizon }) {
  // The spread comes right after the year, so a narrow screen shows the regimes before it scrolls.
  const columns: readonly Column<BacktestYear>[] = [
    { id: 'year', header: 'Year', cell: (year) => year.year },
    { id: 'mean_spread', header: 'Mean spread', numeric: true, cell: (year) => points(year.mean_spread) },
    { id: 'hit_rate', header: 'Hit rate', numeric: true, cell: (year) => formatPercent(year.hit_rate) },
    {
      id: 'top_less_nifty',
      header: 'Top less Nifty 500',
      numeric: true,
      cell: (year) => points(year.mean_top_less_nifty),
    },
    { id: 'months', header: 'Months', numeric: true, cell: (year) => year.months },
    { id: 'hits', header: 'Hits', numeric: true, cell: (year) => year.hits },
  ]
  return (
    <section className={styles.section} aria-label="By year">
      <h3 className={styles.subheading}>By year, {horizon.months}-month windows</h3>
      <p className={styles.hint}>Each year holds the windows that start in it. Spreads are means, in percentage points.</p>
      <DataTable
        caption={`By year, ${horizon.months}-month windows`}
        columns={columns}
        rows={horizon.by_year}
        rowKey={(year) => String(year.year)}
        empty={<p className={styles.hint}>No year has a tested month.</p>}
      />
    </section>
  )
}

function Biases({ backtest }: { backtest: Backtest }) {
  const listId = useId()
  const units = backtest.cap_list_period_end
    ? `Each sector’s return weights its members by share counts implied from AMFI’s market-cap list for the six months ended ${formatIstDate(backtest.cap_list_period_end)}, today’s list, held for every past month. ${backtest.members_with_units} of ${backtest.members} members have one; the rest are left out of sector returns.`
    : 'No AMFI market-cap list was in use, so no member had a share count to weight a sector’s return by.'
  return (
    <section className={styles.section}>
      <h3 id={listId} className={styles.subheading}>
        What flatters it
      </h3>
      <p className={styles.note}>
        Read this as a sanity check of the sector model, not evidence of an edge. The past looks better here than it
        was:
      </p>
      <ul className={styles.list} aria-labelledby={listId}>
        <li>
          <strong>Survivorship.</strong> Every month reads today’s {backtest.members} Nifty 500 members in their
          current sectors. Companies that left the index or failed are missing from every past sector, which flatters
          the past.
        </li>
        <li>
          <strong>Share counts.</strong> {units}
        </li>
        <li>
          <strong>Statements.</strong> A year’s statement counts from 2 months after the year it covers ended. That is
          an assumption about when it was public, not its filing date.
        </li>
        <li>
          <strong>Costs.</strong> No transaction cost is taken.
        </li>
      </ul>
    </section>
  )
}

function FactorsRead({ backtest }: { backtest: Backtest }) {
  const total = backtest.months.length
  function weighedText(factor: Backtest['factors'][number]['factor']): string {
    const weighed = backtest.months.filter((month) => month.factors.includes(factor))
    const first = weighed[0]
    if (!first) return 'never weighed: no month had its data'
    if (weighed.length === total) return 'weighed in every month'
    return `weighed in ${weighed.length} of ${total} months, from ${formatIstMonth(first.month_end)}`
  }
  return (
    <section className={styles.section}>
      <h3 className={styles.subheading}>Factors read</h3>
      <ul className={styles.list}>
        {backtest.factors.map((factor) => (
          <li key={factor.factor}>
            <strong>{factor.name}</strong>, weight {formatExact(factor.weight)}: {weighedText(factor.factor)}.
          </li>
        ))}
        {backtest.unweighed.map((factor) => (
          <li key={factor.factor}>
            <strong>{factor.name}</strong> weighs 0{factor.factor === 'valuation' ? ' by default' : ''}, so it was not
            read.
          </li>
        ))}
        <li>
          Factors 1 and 2, macro tailwind and activity acceleration, can only be judged going forward, from stored
          runs. Factor 7, foreign flows, is not built.
        </li>
      </ul>
      <p className={styles.hint}>A month weighs only the factors that had data at its end, so early months rank on fewer.</p>
    </section>
  )
}

function RunDetails({ backtest }: { backtest: Backtest }) {
  return (
    <section className={styles.section} aria-label="The run">
      <h3 className={styles.subheading}>The run</h3>
      <dl className={styles.run}>
        <div>
          <dt>Taken</dt>
          <dd>{formatIstDateTime(backtest.taken_at)}</dd>
        </div>
        <div>
          <dt>How</dt>
          <dd>{backtest.by_schedule ? 'On the monthly schedule' : 'By hand'}</dd>
        </div>
        <div>
          <dt>First month</dt>
          <dd>{formatIstDate(backtest.first_month)}</dd>
        </div>
        <div>
          <dt>Last month</dt>
          <dd>{formatIstDate(backtest.last_month)}</dd>
        </div>
        <div>
          <dt>Members read</dt>
          <dd>
            {backtest.members} today, {backtest.members_with_units} with a share count
          </dd>
        </div>
        <div className={styles.wide}>
          <dt>Thirds</dt>
          <dd>{backtest.thirds}</dd>
        </div>
        <div className={styles.wide}>
          <dt>Rules</dt>
          <dd className={styles.codes}>
            {[backtest.method, backtest.scoring_method, ...backtest.reader_methods].join(' · ')}
          </dd>
        </div>
      </dl>
    </section>
  )
}
