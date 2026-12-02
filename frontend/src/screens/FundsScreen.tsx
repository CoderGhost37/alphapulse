import Big from 'big.js'
import { useId, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import {
  PAGE_SIZE,
  useFund,
  useFunds,
  type Fund,
  type FundDetail,
  type FundSort,
  type RollingHorizon,
  type RollingWindow,
  type SchemeTaxClass,
  type TerMonth,
} from '../api/funds'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, type CalculationInput, CalculationDrawer } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { LineChart } from '../components/LineChart'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { Sheet } from '../components/Sheet'
import {
  changeBetween,
  formatIstDate,
  formatIstDateTime,
  formatIstMonth,
  formatNav,
  formatPercent,
  formatQuantity,
} from '../lib/format'
import { ExitLoadSection } from './ExitLoadSection'
import styles from './FundsScreen.module.css'
import { SCHEME_CLASSES, SCHEME_CLASS_LABELS } from './taxLabels'

const NAV_SOURCE = 'AMFI NAV'
const SORTS: readonly { id: FundSort; label: string }[] = [
  { id: 'median_3y', label: '3-year median rolling return, highest first' },
  { id: 'consistency', label: 'Consistency, highest first' },
  { id: 'ter', label: 'TER, lowest first' },
  { id: 'name', label: 'Name' },
]
const PLAN_LABELS = { direct: 'Direct plan', regular: 'Regular plan' } as const
const QUANTILES = {
  median: { label: 'Median', fraction: '0.5' },
  p10: { label: '10th percentile', fraction: '0.1' },
  p90: { label: '90th percentile', fraction: '0.9' },
} as const
type Quantile = keyof typeof QUANTILES

function variant(fund: Pick<Fund, 'plan' | 'option'>): string {
  return [fund.plan && PLAN_LABELS[fund.plan], fund.option].filter(Boolean).join(', ')
}

function years(count: number): string {
  return count === 1 ? '1 year' : `${count} years`
}

function Figure({ open, label, children }: { open: () => void; label: string; children: ReactNode }) {
  return (
    <button type="button" className={styles.figure} onClick={open} aria-label={label}>
      {children}
    </button>
  )
}

export function FundsScreen() {
  const { code } = useParams()
  const navigate = useNavigate()
  const [category, setCategory] = useState<string | null>(null)
  const [taxClass, setTaxClass] = useState<SchemeTaxClass | null>(null)
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<FundSort>('median_3y')
  const [offset, setOffset] = useState(0)
  const funds = useFunds({ category, taxClass, search, sort, offset })
  const ids = { category: useId(), taxClass: useId(), search: useId(), sort: useId() }
  const open = code !== undefined && /^\d+$/.test(code) ? Number(code) : null

  function reset<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value)
      setOffset(0)
    }
  }

  const data = funds.data
  const columns: readonly Column<Fund>[] = [
    {
      id: 'scheme',
      header: 'Scheme',
      cell: (fund) => (
        <span className={styles.scheme}>
          <Link to={`/funds/${fund.amfi_code}`} className={styles.link}>
            {fund.name}
          </Link>
          <span className={styles.hint}>
            {variant(fund) && `${variant(fund)}. `}
            {fund.category ?? 'No category'}. AMFI code {fund.amfi_code}.
            {fund.tax_class && ` ${SCHEME_CLASS_LABELS[fund.tax_class]}.`}
            {fund.pays_out && ' Pays out, so its NAV return leaves the payouts out.'}
          </span>
        </span>
      ),
    },
    {
      id: 'ter',
      header: 'TER',
      numeric: true,
      cell: (fund) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>TER </span>
          {fund.ter_percent ? formatPercent(fund.ter_percent) : <span className={styles.muted}>No TER</span>}
        </span>
      ),
    },
    {
      id: 'median',
      header: '3-year median',
      numeric: true,
      cell: (fund) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>3-year median </span>
          {fund.median_3y_percent ? <Change kind="percent" value={fund.median_3y_percent} /> : <span className={styles.muted}>Too little history</span>}
        </span>
      ),
    },
    {
      id: 'consistency',
      header: 'Beat category median',
      numeric: true,
      cell: (fund) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>Beat category median </span>
          {fund.consistency_3y_percent ? (
            `${formatPercent(fund.consistency_3y_percent, { decimals: 0 })} of ${fund.benchmarked_3y}`
          ) : (
            <span className={styles.muted}>No median</span>
          )}
        </span>
      ),
    },
    {
      id: 'nav',
      header: 'NAV',
      numeric: true,
      cell: (fund) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>NAV </span>
          {formatNav(fund.nav)}
          <span className={styles.hint}>{formatIstDate(fund.nav_date)}</span>
        </span>
      ),
    },
  ]

  return (
    <Page>
      <PageHeader
        title="Funds"
        description="Every live AMFI scheme, compared on cost and on rolling returns worked from AMFI's NAVs and TER files. Open a scheme for its NAV chart, TER history and rolling returns, each figure with its working."
        meta={
          data?.newest_nav_date && (
            <span className={styles.hint}>
              NAVs to {formatIstDate(data.newest_nav_date)}. A scheme with no NAV since {formatIstDate(data.live_from)} has
              stopped and is not listed.
            </span>
          )
        }
      />
      <Card title="Find schemes">
        <div className={styles.form}>
          <label className={styles.field} htmlFor={ids.search}>
            <span>Name, AMFI code or ISIN</span>
            <Input
              id={ids.search}
              type="search"
              value={search}
              onChange={(event) => reset(setSearch)(event.target.value)}
            />
          </label>
          <label className={styles.field} htmlFor={ids.category}>
            <span>SEBI category</span>
            <NativeSelect id={ids.category} value={category ?? ''} onChange={(event) => reset(setCategory)(event.target.value || null)}>
              <option value="">Every category</option>
              {data?.categories.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label} ({formatQuantity(String(item.count))})
                </option>
              ))}
            </NativeSelect>
          </label>
          <label className={styles.field} htmlFor={ids.taxClass}>
            <span>Tax class</span>
            <NativeSelect
              id={ids.taxClass}
              value={taxClass ?? ''}
              onChange={(event) => reset(setTaxClass)(SCHEME_CLASSES.find((key) => key === event.target.value) ?? null)}
            >
              <option value="">Every class</option>
              {SCHEME_CLASSES.map((key) => (
                <option key={key} value={key}>
                  {SCHEME_CLASS_LABELS[key]}
                </option>
              ))}
            </NativeSelect>
          </label>
          <label className={styles.field} htmlFor={ids.sort}>
            <span>Sort by</span>
            <NativeSelect
              id={ids.sort}
              value={sort}
              onChange={(event) => reset(setSort)(SORTS.find((item) => item.id === event.target.value)?.id ?? sort)}
            >
              {SORTS.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </NativeSelect>
          </label>
        </div>
        <p className={styles.hint}>
          Consistency is the share of 3-year windows, ending at each month end of the last 5 years, that beat the
          median of the same category and plan. A scheme without the sorted figure comes last.
        </p>
      </Card>
      <Card title={data ? `${formatQuantity(String(data.total))} schemes` : 'Schemes'}>
        {funds.isPending && <LoadingSkeleton shapes={['table']}>Loading the schemes.</LoadingSkeleton>}
        {funds.isError && (
          <p role="alert" className={styles.error}>
            {funds.error.message}
          </p>
        )}
        {data && (
          <>
            <DataTable
              caption="Live schemes"
              columns={columns}
              rows={data.funds}
              rowKey={(fund) => String(fund.amfi_code)}
              stacked
              empty={<p className={styles.hint}>No live scheme matches.</p>}
            />
            <div className={styles.actions}>
              <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                Previous
              </Button>
              <span className={styles.hint}>
                {data.total > 0 &&
                  `${formatQuantity(String(offset + 1))} to ${formatQuantity(String(Math.min(offset + PAGE_SIZE, data.total)))} of ${formatQuantity(String(data.total))}`}
              </span>
              <Button disabled={offset + PAGE_SIZE >= data.total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                Next
              </Button>
            </div>
          </>
        )}
      </Card>
      <FundSheet code={open} onClose={() => navigate('/funds')} />
    </Page>
  )
}

function FundSheet({ code, onClose }: { code: number | null; onClose: () => void }) {
  const fund = useFund(code)
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  return (
    <>
      <Sheet open={code !== null} onClose={onClose} title={fund.data?.scheme.name ?? 'Scheme'}>
        {fund.isPending && <LoadingSkeleton shapes={['chart', 'text']}>Loading the scheme.</LoadingSkeleton>}
        {fund.isError && (
          <p role="alert" className={styles.error}>
            {fund.error.message}
          </p>
        )}
        {fund.data && <SchemeSheet fund={fund.data} show={setCalculation} />}
      </Sheet>
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
    </>
  )
}

function SchemeSheet({ fund, show }: { fund: FundDetail; show: (calculation: Calculation) => void }) {
  const scheme = fund.scheme
  return (
    <div className={styles.sheet}>
      <section aria-label="Scheme" className={styles.facts}>
        <p className={styles.hint}>
          {[variant(scheme), scheme.amc, `AMFI code ${scheme.amfi_code}`].filter(Boolean).join('. ')}.
        </p>
        <p className={styles.hint}>
          {scheme.category ?? 'No SEBI category'}.{' '}
          {fund.tax_class
            ? `Tax class: ${SCHEME_CLASS_LABELS[fund.tax_class.tax_class]}${fund.tax_class.overridden ? ', overridden' : ''}.`
            : 'No tax class yet.'}
        </p>
        {scheme.latest_nav && fund.navs.length < 2 && (
          <p className={styles.nav}>
            {formatNav(scheme.latest_nav.nav)}{' '}
            <span className={styles.hint}>
              {NAV_SOURCE}, NAV dated {formatIstDate(scheme.latest_nav.nav_date)}
            </span>
          </p>
        )}
        {fund.pays_out && (
          <p className={styles.warning}>
            This option pays out (IDCW, dividend or bonus). Its NAV drops at each payout, so its NAV returns leave the
            payouts out, and it never sets a category median.
          </p>
        )}
        {!fund.live && (
          <p className={styles.warning}>
            No NAV since {formatIstDate(fund.latest_nav_date)}: the scheme stopped, merged or closed.
          </p>
        )}
      </section>
      <PortfolioOnly>
        <ExitLoadSection code={scheme.amfi_code} />
      </PortfolioOnly>
      <NavChart fund={fund} />
      <RollingSection fund={fund} show={show} />
      <TerSection fund={fund} show={show} />
    </div>
  )
}

function NavChart({ fund }: { fund: FundDetail }) {
  const navs = fund.navs
  if (navs.length < 2) {
    return (
      <section aria-labelledby="fund-nav" className={styles.section}>
        <h3 id="fund-nav" className={styles.heading}>
          NAV
        </h3>
        <p className={styles.hint}>
          {navs.length === 0 ? 'No NAV stored.' : 'One NAV stored, so there is no line yet. The history backfill adds older NAVs.'}
        </p>
      </section>
    )
  }
  // The last NAV of each month keeps the line readable over ten years of days.
  const monthly = navs.filter((point, index) => index === navs.length - 1 || navs[index + 1]!.nav_date.slice(0, 7) !== point.nav_date.slice(0, 7))
  const first = navs[0]!
  const previous = navs[navs.length - 2]!
  const last = navs[navs.length - 1]!
  const change = changeBetween(previous.nav, last.nav)
  const yearBefore = `${Number(last.nav_date.slice(0, 4)) - 1}${last.nav_date.slice(4)}`
  const year = navs.filter((point) => point.nav_date > yearBefore).map((point) => point.nav)
  const low = year.reduce((min, nav) => (new Big(nav).lt(min) ? nav : min))
  const high = year.reduce((max, nav) => (new Big(nav).gt(max) ? nav : max))
  return (
    <section aria-labelledby="fund-nav" className={styles.section}>
      <div className={styles.navHeader}>
        <h3 id="fund-nav" className={styles.heading}>
          NAV
        </h3>
        <div className={styles.navLatest}>
          <p className={styles.navValue}>{formatNav(last.nav)}</p>
          <p className={styles.hint}>
            {NAV_SOURCE} · {formatIstDate(last.nav_date)}
          </p>
        </div>
      </div>
      <div className={styles.navRow}>
        <p className={styles.navChange}>
          <span>
            <Change kind="inr" value={change.diff} />
            {change.percent !== null && (
              <>
                {' ('}
                <Change kind="percent" value={change.percent} />)
              </>
            )}
          </span>
          <span className={styles.muted}>since {formatIstDate(previous.nav_date)}</span>
          <span className={styles.pill}>End of day</span>
        </p>
        <p className={styles.navRange}>
          52-week low <span className="tabular">{formatNav(low)}</span> · high{' '}
          <span className="tabular">{formatNav(high)}</span>
        </p>
      </div>
      <LineChart
        summary={`NAV at the last NAV date of each month, ${monthly.length} months from ${formatIstDate(first.nav_date)} to ${formatIstDate(last.nav_date)}, from ${formatNav(first.nav)} to ${formatNav(last.nav)}.`}
        points={monthly.map((point) => ({ label: formatIstMonth(point.nav_date), value: point.nav }))}
        unit="NAV (₹)"
        tone="price"
      />
      <p className={styles.hint}>
        {formatQuantity(String(navs.length))} NAVs stored from {formatIstDate(first.nav_date)}; the line shows each month's last.
      </p>
    </section>
  )
}

function windowInput(window: RollingWindow): CalculationInput {
  return {
    name: `Window ending ${formatIstDate(window.month_end)}`,
    value: formatPercent(window.cagr_percent, { signed: true }),
    source: `${NAV_SOURCE} ${formatNav(window.start_nav)} on ${formatIstDate(window.start)} to ${formatNav(window.end_nav)} on ${formatIstDate(window.end)}`,
    asOf: window.end,
  }
}

function cagrStep(window: RollingWindow, horizon: number) {
  return {
    description: `Each window's CAGR: (end NAV ÷ start NAV)^(1 ÷ ${horizon}) − 1, with the NAV on or before each date and at most 7 days older. The latest window:`,
    expression: `(${formatNav(window.end_nav)} ÷ ${formatNav(window.start_nav)})^(1 ÷ ${horizon}) − 1`,
    result: formatPercent(window.cagr_percent, { signed: true }),
  }
}

function quantileCalculation(name: string, horizon: RollingHorizon, which: Quantile): Calculation {
  const { label, fraction } = QUANTILES[which]
  const value = horizon[`${which}_percent`]
  const count = horizon.window_count
  const title = `${label} of ${years(horizon.years)} rolling returns`
  const latest = horizon.windows[horizon.windows.length - 1]
  if (value == null || !latest) {
    return {
      title,
      result: { label: name, value: 'No value' },
      formula: 'Needs at least 12 month-end windows.',
      inputs: horizon.windows.map(windowInput),
      steps: [{ description: `Only ${count} windows have a NAV at both ends.`, result: 'No value' }],
    }
  }
  const rank = 1 + (count - 1) * Number(fraction)
  return {
    title,
    result: { label: name, value: formatPercent(value, { signed: true }) },
    formula: `the value at rank 1 + (windows − 1) × ${fraction} of the sorted window CAGRs, between the two nearest ranks`,
    inputs: horizon.windows.map(windowInput),
    steps: [
      cagrStep(latest, horizon.years),
      {
        description: `Sort the ${count} window CAGRs from lowest. Rank 1 + (${count} − 1) × ${fraction} = ${rank}, so ${Number.isInteger(rank) ? `it is the value at rank ${rank}` : `it lies between ranks ${Math.floor(rank)} and ${Math.ceil(rank)}`}.`,
        expression: `rank ${rank}`,
        result: formatPercent(value, { signed: true }),
      },
    ],
  }
}

function consistencyCalculation(name: string, horizon: RollingHorizon): Calculation {
  const compared = horizon.windows.filter((window) => window.category_median_percent != null)
  const title = `${years(horizon.years)} windows that beat the category median`
  const value = horizon.consistency_percent
  return {
    title,
    result: { label: name, value: value ? `${formatPercent(value)} (${horizon.beats} of ${horizon.benchmarked})` : 'No value' },
    formula: 'windows above the category median ÷ windows with a category median × 100',
    inputs: compared.map((window) => ({
      name: `Window ending ${formatIstDate(window.month_end)}`,
      value: `${formatPercent(window.cagr_percent, { signed: true })} against ${formatPercent(window.category_median_percent, { signed: true })}`,
      source: window.beat ? 'Beat the category median' : 'Did not beat the category median',
      asOf: window.end,
    })),
    steps: [
      {
        description: `The category median at a month end is the median CAGR of the same category and plan's schemes with that window (${horizon.peers} schemes set them), leaving out options that pay out. It needs 3 schemes. Equal to the median does not beat it.`,
        result: `${horizon.benchmarked} of ${horizon.window_count} windows have one`,
      },
      {
        description: 'Windows that beat it, as a share of those compared.',
        expression: `${horizon.beats} ÷ ${horizon.benchmarked} × 100`,
        result: value ? formatPercent(value) : 'No value',
      },
    ],
  }
}

function pointCalculation(name: string, horizon: RollingHorizon): Calculation | null {
  const point = horizon.point
  if (!point) return null
  return {
    title: `Latest ${years(horizon.years)} return`,
    result: { label: name, value: formatPercent(point.cagr_percent, { signed: true }) },
    formula: `(end NAV ÷ start NAV)^(1 ÷ ${horizon.years}) − 1`,
    inputs: [
      { name: `NAV on ${formatIstDate(point.start)}`, value: formatNav(point.start_nav), source: NAV_SOURCE, asOf: point.start },
      { name: `NAV on ${formatIstDate(point.end)}`, value: formatNav(point.end_nav), source: NAV_SOURCE, asOf: point.end },
    ],
    steps: [
      {
        description: `From the latest NAV back ${years(horizon.years)}, reading the NAV on or before that day.`,
        expression: `(${formatNav(point.end_nav)} ÷ ${formatNav(point.start_nav)})^(1 ÷ ${horizon.years}) − 1`,
        result: formatPercent(point.cagr_percent, { signed: true }),
      },
    ],
  }
}

function ReturnFigure({ value, open, label }: { value: string | null | undefined; open: () => void; label: string }) {
  return (
    <Figure open={open} label={label}>
      {value != null ? <Change kind="percent" value={value} /> : <span className={styles.muted}>–</span>}
    </Figure>
  )
}

function RollingSection({ fund, show }: { fund: FundDetail; show: (calculation: Calculation) => void }) {
  const rolling = fund.rolling
  const name = fund.scheme.name
  if (!rolling) {
    return (
      <section aria-labelledby="fund-rolling" className={styles.section}>
        <h3 id="fund-rolling" className={styles.heading}>
          Rolling returns
        </h3>
        <p className={styles.hint}>{fund.rolling_reason}</p>
      </section>
    )
  }
  const columns: readonly Column<RollingHorizon>[] = [
    { id: 'horizon', header: 'Horizon', cell: (horizon) => <strong>{years(horizon.years)}</strong> },
    {
      id: 'latest',
      header: 'Latest',
      numeric: true,
      cell: (horizon) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>Latest </span>
          <ReturnFigure
            value={horizon.point?.cagr_percent}
            label={`Latest ${years(horizon.years)} return, how was this calculated`}
            open={() => {
              const calculation = pointCalculation(name, horizon)
              if (calculation) show(calculation)
            }}
          />
        </span>
      ),
    },
    ...(['p10', 'median', 'p90'] as const).map((which) => ({
      id: which,
      header: QUANTILES[which].label,
      numeric: true,
      cell: (horizon: RollingHorizon) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>{QUANTILES[which].label} </span>
          <ReturnFigure
            value={horizon[`${which}_percent`]}
            label={`${QUANTILES[which].label} of ${years(horizon.years)} rolling returns, how was this calculated`}
            open={() => show(quantileCalculation(name, horizon, which))}
          />
        </span>
      ),
    })),
    {
      id: 'beat',
      header: 'Beat category median',
      numeric: true,
      cell: (horizon) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>Beat category median </span>
          <Figure
            open={() => show(consistencyCalculation(name, horizon))}
            label={`${years(horizon.years)} windows that beat the category median, how was this calculated`}
          >
            {horizon.consistency_percent
              ? `${formatPercent(horizon.consistency_percent, { decimals: 0 })} of ${horizon.benchmarked}`
              : 'No median'}
          </Figure>
        </span>
      ),
    },
    {
      id: 'windows',
      header: 'Windows',
      numeric: true,
      cell: (horizon) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>Windows </span>
          {horizon.window_count}
        </span>
      ),
    },
  ]
  return (
    <section aria-labelledby="fund-rolling" className={styles.section}>
      <h3 id="fund-rolling" className={styles.heading}>
        Rolling returns
      </h3>
      <p className={styles.hint}>
        CAGR over windows ending at each month end of the last {rolling.lookback_years} years, as of{' '}
        {formatIstDate(rolling.as_of)}, worked {formatIstDateTime(rolling.computed_at)}. A distribution needs{' '}
        {rolling.min_windows} windows.
      </p>
      <DataTable caption="Rolling returns by horizon" columns={columns} rows={rolling.horizons} rowKey={(horizon) => String(horizon.years)} stacked />
      {rolling.horizons.map((horizon) => (
        <details key={horizon.years} className={styles.details}>
          <summary>
            Every {horizon.years}-year window ({horizon.window_count})
          </summary>
          <WindowTable horizon={horizon} />
        </details>
      ))}
    </section>
  )
}

function WindowTable({ horizon }: { horizon: RollingHorizon }) {
  const columns: readonly Column<RollingWindow>[] = [
    { id: 'end', header: 'Month end', cell: (window) => formatIstDate(window.month_end) },
    {
      id: 'navs',
      header: 'NAVs read',
      cell: (window) => `${formatNav(window.start_nav)} on ${formatIstDate(window.start)}, ${formatNav(window.end_nav)} on ${formatIstDate(window.end)}`,
    },
    { id: 'cagr', header: 'CAGR', numeric: true, cell: (window) => <Change kind="percent" value={window.cagr_percent} /> },
    {
      id: 'median',
      header: 'Category median',
      numeric: true,
      cell: (window) =>
        window.category_median_percent != null ? <Change kind="percent" value={window.category_median_percent} /> : <span className={styles.muted}>None</span>,
    },
    { id: 'beat', header: 'Beat', cell: (window) => (window.beat == null ? '–' : window.beat ? 'Yes' : 'No') },
  ]
  return (
    <DataTable
      caption={`Every ${horizon.years}-year window`}
      columns={columns}
      rows={[...horizon.windows].reverse()}
      rowKey={(window) => window.month_end}
      stacked
      empty={<p className={styles.hint}>No window has a NAV at both ends.</p>}
    />
  )
}

function terCalculation(fund: FundDetail, month: TerMonth): Calculation {
  const source = `AMFI TER file, ${month.artifact.name}`
  const plan = fund.ter.basis
  const parts: CalculationInput[] = [
    { name: 'Regular plan, base', value: formatPercent(month.regular_base_percent), source, asOf: month.ter_date },
    { name: 'Regular plan, total TER', value: formatPercent(month.regular_total_percent), source, asOf: month.ter_date },
    { name: 'Direct plan, base', value: formatPercent(month.direct_base_percent), source, asOf: month.ter_date },
    { name: 'Direct plan, total TER', value: formatPercent(month.direct_total_percent), source, asOf: month.ter_date },
    ...month.components.map((part) => ({
      name: `${PLAN_LABELS[part.plan as keyof typeof PLAN_LABELS] ?? part.plan}, ${part.label.replace(' (%)', '')}`,
      value: formatPercent(part.value_percent),
      source,
      asOf: month.ter_date,
    })),
  ]
  const which =
    plan === 'direct'
      ? 'the Direct plan total, since this is a direct plan'
      : plan === 'regular'
        ? 'the Regular plan total, since this is a regular plan'
        : plan === 'only_plan_filed'
          ? 'the one plan AMFI filed it under, the other plan being all zero'
          : 'no column: the scheme has no plan and AMFI filed both'
  return {
    title: `TER for ${formatIstMonth(month.month)}`,
    result: { label: fund.scheme.name, value: month.ter_percent ? `${formatPercent(month.ter_percent)} a year` : 'No value' },
    formula: 'the total TER AMFI publishes for the scheme’s plan, as published',
    inputs: parts,
    steps: [
      {
        description: `AMFI's file for ${formatIstMonth(month.month)} has a row for each TER date; the latest is ${formatIstDate(month.ter_date)}, under NSDL code ${month.nsdl_code}. This scheme's TER is ${which}. The parts are shown as AMFI sends them, not added up again.`,
        result: month.ter_percent ? formatPercent(month.ter_percent) : 'No value',
      },
    ],
  }
}

function TerSection({ fund, show }: { fund: FundDetail; show: (calculation: Calculation) => void }) {
  const months = fund.ter.months
  const columns: readonly Column<TerMonth>[] = [
    { id: 'month', header: 'Month', cell: (month) => formatIstMonth(month.month) },
    {
      id: 'ter',
      header: 'TER',
      numeric: true,
      cell: (month) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>TER </span>
          <Figure open={() => show(terCalculation(fund, month))} label={`TER for ${formatIstMonth(month.month)}, how was this calculated`}>
            {month.ter_percent ? formatPercent(month.ter_percent) : '–'}
          </Figure>
        </span>
      ),
    },
    {
      id: 'date',
      header: 'TER date',
      cell: (month) => (
        <span className={styles.figureCell}>
          <span className={styles.cellLabel}>TER date </span>
          {formatIstDate(month.ter_date)}
        </span>
      ),
    },
    {
      id: 'plans',
      header: 'Regular and direct',
      cell: (month) => (
        <span className={styles.hint}>
          Regular {formatPercent(month.regular_total_percent)}, direct {formatPercent(month.direct_total_percent)}
        </span>
      ),
    },
  ]
  const terPoints = [...months].reverse().filter((month) => month.ter_percent != null)
  return (
    <section aria-labelledby="fund-ter" className={styles.section}>
      <h3 id="fund-ter" className={styles.heading}>
        TER history
      </h3>
      {fund.ter.lines.length === 0 ? (
        <p className={styles.hint}>
          AMFI's TER file has no line matched to this scheme. A line is matched only when its name is the scheme's name in
          AMFI's scheme master; unmatched lines are listed on each TER fetch, never guessed.
        </p>
      ) : (
        <p className={styles.hint}>
          From AMFI's TER file as {fund.ter.lines.map((line) => `${line.name} (${line.nsdl_code})`).join(' and ')}.
        </p>
      )}
      {terPoints.length >= 2 && (
        <LineChart
          summary={`Total TER at ${terPoints.length} month ends from ${formatIstMonth(terPoints[0]!.month)} to ${formatIstMonth(terPoints[terPoints.length - 1]!.month)}. Every value is in the table below.`}
          points={terPoints.map((month) => ({ label: formatIstMonth(month.month), value: month.ter_percent! }))}
          unit="TER (% a year)"
        />
      )}
      {months.length > 0 && (
        <DataTable caption="TER by month" columns={columns} rows={months} rowKey={(month) => `${month.month}-${month.nsdl_code}`} stacked />
      )}
    </section>
  )
}
