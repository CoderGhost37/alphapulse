import { useQueryClient } from '@tanstack/react-query'
import { Waves } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  useTrendCalm,
  useTrendCalmAdvice,
  type TrendCalm,
  type TrendCalmAdvice,
  type TrendCalmBuy,
  type TrendCalmHeld,
  type TrendCalmLeft,
  type TrendCalmMember,
  type TrendCalmReason,
  type TrendCalmRecord,
} from '../api/trendcalm'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LineChart } from '../components/LineChart'
import { LoadFailed } from '../components/LoadFailed'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Input } from '../components/ui/input'
import { formatAboutInr, formatIstDate, formatIstMonth, formatPercent, formatRupees, formatShares, istDateOf } from '../lib/format'
import { PortfolioOnly, UnlockForm } from '../shell/PortfolioGate'
import styles from './TrendCalmScreen.module.css'
import {
  INDEX_FUND_NOTE,
  NO_EFFORT,
  CHART_NOTE,
  REFRESH_FAILED,
  SELL_ALL,
  SHORT_TERM,
  TRACKING_NOTE,
  calmReason,
  expiredLine,
  fellTo,
  keptLine,
  leavingOn,
  WARNINGS,
  firstPublished,
  fundStill,
  growwWaiting,
  leftWhen,
  leftWhy,
  monthPair,
  openLine,
  restatedLine,
  sleeveName,
  dueLine,
  stalePrice,
  staleInWindow,
  startThen,
  totalLine,
  trendAfter,
  trendBefore,
  upcomingLine,
  waitingLine,
  windowLine,
  youHold,
} from './trendCalmSentences'

const BUDGET_KEY = 'alphapulse.trendcalm.budget'
const DEFAULT_BUDGET = '150000'
const BUDGET_PATTERN = /^[0-9]{1,12}(\.[0-9]{1,2})?$/

export function TrendCalmScreen() {
  const reading = useTrendCalm()
  const page = reading.data?.kind === 'page' ? reading.data.page : null
  useNewDayReadsAgain()
  return (
    <Page>
      <PageHeader
        title="Trend & Calm"
        description={page ? page.rule_text.join(' ') : 'A second long-term stock rule: ten stocks with a steady trend and ten calm ones, reviewed twice a year.'}
        meta={page ? <Dates page={page} /> : undefined}
      />
      {reading.isPending && <p role="status">Loading the rule.</p>}
      {reading.isError && <LoadFailed message={reading.error.message} onRetry={() => void reading.refetch()} retrying={reading.isFetching} />}
      {reading.data?.kind === 'missing' && (
        <EmptyState icon={Waves} title="No run of the rule yet">
          <p>The rule is worked out once the day's closes are stored. Its members and record appear here after the first run.</p>
        </EmptyState>
      )}
      {page && <Body page={page} />}
    </Page>
  )
}

function Dates({ page }: { page: TrendCalm }) {
  return (
    <div className={styles.dates}>
      <p>
        Latest review: <strong>{formatIstDate(page.review.trade_date)}</strong> · Next review: <strong>{formatIstDate(page.next_review.trade_date)}</strong>
      </p>
      {page.review.open && <p className={styles.status}>{openLine(page.review.trade_date, page.review.signal_date)}</p>}
      {page.waiting && !(page.review.open && page.waiting.trade_date === page.review.trade_date) && (
        <p className={styles.status}>{waitingLine(page.waiting.trade_date, page.waiting.prices_of)}</p>
      )}
      {page.restated && <p className={styles.status}>{restatedLine(page.review.rule_version, page.rule_version)}</p>}
      {page.first_published && <p>{firstPublished(page.first_published.published_on, page.first_published.review_date)}</p>}
    </div>
  )
}

function Body({ page }: { page: TrendCalm }) {
  return (
    <>
      <PortfolioOnly fallback={<LockedMoney />}>
        <MoneyAndAdvice />
      </PortfolioOnly>
      <Members page={page} />
      <Record page={page} />
      <Card title="The exact rule">
        <dl className={styles.constants}>
          {page.constants.map((constant) => (
            <div key={constant.label}>
              <dt>{constant.label}</dt>
              <dd>{constant.value}</dd>
            </div>
          ))}
        </dl>
      </Card>
    </>
  )
}

function LockedMoney() {
  return (
    <Card title="Your money for this rule">
      <p className={styles.note}>{INDEX_FUND_NOTE}</p>
      <p className={styles.note}>What to do with your own money shows once the portfolio is open on this browser.</p>
      <UnlockForm />
    </Card>
  )
}

function savedBudget(): string {
  try {
    const saved = localStorage.getItem(BUDGET_KEY)
    return saved !== null && validBudget(saved) ? saved : DEFAULT_BUDGET
  } catch {
    return DEFAULT_BUDGET
  }
}

function validBudget(value: string): boolean {
  return BUDGET_PATTERN.test(value) && /[1-9]/.test(value)
}

function MoneyAndAdvice() {
  const [budget, setBudget] = useState(savedBudget)
  const [draft, setDraft] = useState(budget)
  const fieldId = useId()
  const problemId = useId()
  const advice = useTrendCalmAdvice(budget)
  const today = useToday()
  const invalid = !validBudget(draft.trim())

  function submit(event: FormEvent) {
    event.preventDefault()
    const next = draft.trim()
    if (!validBudget(next)) return
    setBudget(next)
    try {
      localStorage.setItem(BUDGET_KEY, next)
    } catch {
      // A browser that refuses storage keeps the amount for this visit only.
    }
  }

  return (
    <>
      <Card title="Your money for this rule">
        <form className={styles.budget} onSubmit={submit} noValidate>
          <label htmlFor={fieldId} className={styles.label}>
            Rupees for this rule
          </label>
          <div className={styles.budgetRow}>
            <Input
              id={fieldId}
              inputMode="decimal"
              autoComplete="off"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              aria-invalid={invalid ? true : undefined}
              aria-describedby={invalid ? problemId : undefined}
            />
            <Button type="submit" variant="secondary" disabled={invalid || draft.trim() === budget}>
              Use this amount
            </Button>
          </div>
          {invalid && (
            <p id={problemId} className={styles.problem} role="alert">
              Enter rupees above 0, with at most two decimal places.
            </p>
          )}
          <p className={styles.note}>Each stock gets a twentieth: {formatRupees(advice.data?.slot ?? null)} a stock.</p>
        </form>
        <p className={styles.note}>{INDEX_FUND_NOTE}</p>
      </Card>
      <Card title="What to do">
        {advice.isPending && <p role="status">Working out what to do.</p>}
        {advice.isError && <LoadFailed message={advice.error.message} onRetry={() => void advice.refetch()} retrying={advice.isFetching} />}
        {advice.data && <Advice advice={advice.data} refreshFailed={advice.isError} today={today} />}
        <p className={styles.note}>{TRACKING_NOTE}</p>
      </Card>
    </>
  )
}

/**
 * Reviews and sizes start and end on IST day boundaries, so a new day reads the page and the
 * advice again together, whatever the last answers said: one day never shows two reviews.
 */
function useNewDayReadsAgain() {
  const queryClient = useQueryClient()
  const today = useToday()
  const readOn = useRef(today)
  useEffect(() => {
    if (readOn.current === today) return
    readOn.current = today
    void queryClient.invalidateQueries({ queryKey: ['trendcalm'] })
  }, [today, queryClient])
}

/** Today's IST date, read again each minute so a tab left open sees the day change. */
function useToday(): string {
  const [today, setToday] = useState(() => istDateOf(Date.now()))
  useEffect(() => {
    const timer = setInterval(() => setToday(istDateOf(Date.now())), 60_000)
    return () => clearInterval(timer)
  }, [])
  return today
}

function Advice({ advice, refreshFailed, today }: { advice: TrendCalmAdvice; refreshFailed: boolean; today: string }) {
  // Sizes are good only to their last day, and only while the advice could be read again.
  const expired = advice.sizes_until !== null && today > advice.sizes_until
  const sizing = advice.sizing && !expired && !refreshFailed
  const sized = advice.buys.filter((buy) => buy.sizing === 'shares')
  let lead: string
  // The header names a wait for the review shown; here only a wait for another review leads.
  if (advice.waiting !== null && advice.waiting.trade_date !== advice.review_date)
    lead = waitingLine(advice.waiting.trade_date, advice.waiting.prices_of)
  else if (advice.upcoming_trade !== null) lead = upcomingLine(advice.upcoming_trade)
  else if (!advice.in_window && advice.next_review <= today) lead = dueLine(advice.next_review)
  else if (!advice.in_window) lead = startThen(advice.next_review)
  else if (advice.groww_waiting === 'stale_groww_sync') lead = staleInWindow(advice.window_ends)
  else if (advice.groww_waiting !== null) lead = growwWaiting(advice.groww_waiting)
  else if (sizing) lead = windowLine(advice.review_date, advice.sizes_until ?? advice.window_ends)
  else if (refreshFailed && advice.sizing) lead = REFRESH_FAILED
  else if (expired && advice.sizes_until !== null) lead = expiredLine(advice.sizes_until)
  else lead = startThen(advice.next_review)
  return (
    <div className={styles.advice}>
      <p className={sizing ? undefined : styles.lead}>{lead}</p>
      {advice.left.length > 0 && (
        <Group title="Left the list">
          {advice.left.map((line) => (
            <LeftRow key={line.isin} line={line} known={advice.groww_waiting === null} />
          ))}
        </Group>
      )}
      {sizing ? (
        <>
          {advice.buys.length > 0 && (
            <Group title="Buy">
              {advice.buys.map((buy) => (
                <BuyRow key={buy.isin} buy={buy} />
              ))}
            </Group>
          )}
          {sized.length > 0 && <p className={styles.note}>{totalLine(advice.buy_amount, advice.buy_charges)}</p>}
          {advice.held.length > 0 && (
            <Group title="Already held">
              {advice.held.map((held) => (
                <HeldRow key={held.isin} held={held} />
              ))}
            </Group>
          )}
        </>
      ) : (
        <Group title="The 20 for now">
          {advice.buys.map((buy) => (
            <Row key={buy.isin} name={buy.name} symbol={buy.symbol} sleeve={buy.sleeve} reason={<Reason sleeve={buy.sleeve} reason={buy.reason} />} />
          ))}
          {advice.held.map((held) => (
            <Row key={held.isin} name={held.name} symbol={held.symbol} sleeve={held.sleeve} reason={<Reason sleeve={held.sleeve} reason={held.reason} />} size={youHold(held.quantity)} />
          ))}
        </Group>
      )}
    </div>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id} className={styles.group}>
      <h3 id={id} className={styles.groupTitle}>
        {title}
      </h3>
      <ul className={styles.rows}>{children}</ul>
    </section>
  )
}

function Row({ name, symbol, sleeve, size, reason, extra }: { name: string; symbol: string | null; sleeve: TrendCalmMember['sleeve']; size?: ReactNode; reason: ReactNode; extra?: ReactNode }) {
  return (
    <li className={styles.row}>
      <div className={styles.stock}>
        <span className={styles.name}>{name}</span>
        <span className={styles.symbol}>{symbol}</span>
        <span className={`${styles.tag} ${sleeve === 'trend' ? styles.trend : styles.calm}`}>{sleeveName(sleeve)}</span>
      </div>
      {size && <div className={styles.size}>{size}</div>}
      <div className={styles.reason}>
        {reason}
        {extra}
      </div>
    </li>
  )
}

function Reason({ sleeve, reason }: { sleeve: TrendCalmMember['sleeve']; reason: TrendCalmReason }) {
  const kept = reason.kept_to === null ? null : keptLine(reason.kept_to)
  if (sleeve === 'calm')
    return (
      <>
        {calmReason(reason)}
        {kept}
      </>
    )
  return (
    <>
      {trendBefore(reason)}
      {reason.r12_pct !== null ? <Change kind="percent" value={reason.r12_pct} decimals={1} /> : '–'}
      {trendAfter(reason)}
      {kept}
    </>
  )
}

function BuyRow({ buy }: { buy: TrendCalmBuy }) {
  let size: ReactNode
  switch (buy.sizing) {
    case 'shares':
      size = (
        <>
          <strong>Buy {formatShares(buy.shares ?? 0)}</strong>
          <span>
            about {formatAboutInr(buy.amount)} at {formatRupees(buy.price?.close)}, the close of {formatIstDate(buy.price?.close_date ?? null)}
          </span>
        </>
      )
      break
    case 'above_slot':
      size = <strong>One share costs more than a slot</strong>
      break
    case 'no_price':
      size = <strong>No price yet</strong>
      break
    case 'stale_price':
      size = <strong>{stalePrice(buy.price?.close_date ?? null)}</strong>
      break
    case 'not_sized':
      size = null
  }
  return <Row name={buy.name} symbol={buy.symbol} sleeve={buy.sleeve} size={size} reason={<Reason sleeve={buy.sleeve} reason={buy.reason} />} />
}

function HeldRow({ held }: { held: TrendCalmHeld }) {
  return <Row name={held.name} symbol={held.symbol} sleeve={held.sleeve} size={<strong>{youHold(held.quantity)}</strong>} reason={<Reason sleeve={held.sleeve} reason={held.reason} />} />
}

function LeftRow({ line, known }: { line: TrendCalmLeft; known: boolean }) {
  return (
    <Row
      name={line.name}
      symbol={line.symbol}
      sleeve={line.sleeve}
      size={line.quantity !== null ? <strong>{youHold(line.quantity)}</strong> : known ? <span>You hold none.</span> : undefined}
      reason={
        <>
          {line.pending ? leavingOn(line) : leftWhen(line)} {leftWhy(line)}
        </>
      }
      extra={
        ((line.quantity !== null && !line.pending) || line.fund_rank !== null) && (
          <ul className={styles.facts}>
            {line.quantity !== null && !line.pending && <li>{SELL_ALL}</li>}
            {line.quantity !== null && !line.pending && <li>{SHORT_TERM}</li>}
            {line.fund_rank !== null && <li>{fundStill(line.fund_rank)}</li>}
          </ul>
        )
      }
    />
  )
}

// ---------------------------------------------------------------- the 20

function Members({ page }: { page: TrendCalm }) {
  const today = useToday()
  const columns: Column<TrendCalmMember>[] = [
    {
      id: 'stock',
      header: 'Stock',
      cell: (row) => (
        <span className={styles.stockCell}>
          <span>{row.name}</span>
          <span className={styles.symbol}>{row.symbol}</span>
        </span>
      ),
    },
    { id: 'sleeve', header: 'Group', cell: (row) => <span className={`${styles.tag} ${row.sleeve === 'trend' ? styles.trend : styles.calm}`}>{sleeveName(row.sleeve)}</span> },
    { id: 'since', header: 'Since', cell: (row) => formatIstDate(row.since) },
    { id: 'sector', header: 'Sector', cell: (row) => row.sector_name ?? '–' },
    { id: 'year', header: '12 months', numeric: true, cell: (row) => (row.r12_pct === null ? '–' : <Change kind="percent" value={row.r12_pct} decimals={1} />) },
    { id: 'vol', header: 'Volatility', numeric: true, cell: (row) => formatPercent(row.vol_pct, { decimals: 1 }) },
    {
      id: 'close',
      header: 'Last close',
      numeric: true,
      cell: (row) => (row.price ? `${formatRupees(row.price.close)} on ${formatIstDate(row.price.close_date)}` : '–'),
    },
  ]
  const ordered = [...page.members].sort((a, b) => (a.sleeve === b.sleeve ? a.since.localeCompare(b.since) : a.sleeve === 'trend' ? -1 : 1))
  return (
    <Card title="The 20" description={`From the review of ${formatIstDate(page.review.trade_date)}, out of the ${page.review.universe_size} most traded.`}>
      <SectorBar members={page.members} />
      <DataTable caption="The rule's 20 stocks" columns={labelled(columns)} rows={ordered} rowKey={(row) => row.isin} stacked />
      {(page.entrants.length > 0 || page.leavers.length > 0 || page.moved.length > 0) && (
        <div className={styles.changes}>
          {page.entrants.length > 0 && (
            <p>
              <strong>{today < page.review.trade_date ? 'Joins at this review:' : 'Joined at this review:'}</strong> {page.entrants.map((stock) => `${stock.name} (${sleeveName(stock.sleeve)})`).join(', ')}.
            </p>
          )}
          {page.leavers.length > 0 && (
            <p>
              <strong>{today < page.review.trade_date ? 'Leaves at this review:' : 'Left at this review:'}</strong> {page.leavers.map((stock) => `${stock.name} (${sleeveName(stock.sleeve)})`).join(', ')}.
            </p>
          )}
          {page.moved.length > 0 && (
            <p>
              <strong>{today < page.review.trade_date ? 'Moves group:' : 'Moved group:'}</strong>{' '}
              {page.moved.map((stock) => `${stock.name} (${sleeveName(stock.from_sleeve)} to ${sleeveName(stock.to_sleeve)})`).join(', ')}.
            </p>
          )}
        </div>
      )}
    </Card>
  )
}

function SectorBar({ members }: { members: readonly TrendCalmMember[] }) {
  const counts = new Map<string, number>()
  for (const member of members) {
    const name = member.sector_name ?? 'No sector'
    counts.set(name, (counts.get(name) ?? 0) + 1)
  }
  const sectors = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  return (
    <figure className={styles.sectors} aria-label="The 20 by sector">
      <div className={styles.sectorBar} aria-hidden>
        {sectors.map(([name, count], index) => (
          <span key={name} className={styles.sectorPart} style={{ flexGrow: count, background: `var(--ap-chart-${(index % 8) + 1})` }} />
        ))}
      </div>
      <figcaption className={styles.sectorLegend}>
        {sectors.map(([name, count], index) => (
          <span key={name}>
            <span className={styles.swatch} style={{ background: `var(--ap-chart-${(index % 8) + 1})` }} aria-hidden />
            {name} {count}
          </span>
        ))}
      </figcaption>
    </figure>
  )
}

// ---------------------------------------------------------------- the record

const PERIOD_NAMES: Record<string, string> = { whole: 'Whole period' }

function periodName(period: TrendCalmRecord['periods'][number]): string {
  return PERIOD_NAMES[period.key] ?? `${formatIstMonth(period.start)} to ${formatIstMonth(period.end)}`
}

function Pct({ value }: { value: string | null }) {
  return value === null ? <>–</> : <Change kind="percent" value={value} />
}

function Record({ page }: { page: TrendCalm }) {
  const ids = useId()
  const record = page.record
  const whole = record.periods.find((period) => period.key === 'whole')
  const points = record.chart.map((point) => ({ label: formatIstMonth(point.day), value: point.rule }))
  const nifty = record.chart.map((point) => point.nifty)
  const periodColumns: Column<TrendCalmRecord['periods'][number]>[] = [
    { id: 'period', header: 'Period', cell: periodName },
    { id: 'rule', header: 'Rule, after charges and tax', numeric: true, cell: (row) => <Pct value={row.rule} /> },
    { id: 'gross', header: 'Rule, before them', numeric: true, cell: (row) => <Pct value={row.gross} /> },
    { id: 'basket', header: 'All 100, equal parts, no costs', numeric: true, cell: (row) => <Pct value={row.basket} /> },
    { id: 'nifty', header: 'Nifty 50', numeric: true, cell: (row) => <Pct value={row.nifty} /> },
  ]
  const yearColumns: Column<TrendCalmRecord['calendar_years'][number]>[] = [
    { id: 'year', header: 'Year', cell: (row) => String(row.year) },
    { id: 'rule', header: 'Rule', numeric: true, cell: (row) => <Pct value={row.rule} /> },
    { id: 'nifty', header: 'Nifty 50', numeric: true, cell: (row) => <Pct value={row.nifty} /> },
  ]
  const startColumns: Column<TrendCalmRecord['starts'][number]>[] = [
    { id: 'years', header: 'Held for', cell: (row) => `${row.years} years` },
    { id: 'count', header: 'Starts', numeric: true, cell: (row) => String(row.count) },
    { id: 'profit', header: 'Ended in profit', numeric: true, cell: (row) => String(row.in_profit) },
    { id: 'ahead', header: 'Ahead of the Nifty 50', numeric: true, cell: (row) => String(row.ahead) },
    { id: 'median', header: 'Median a year, rule and Nifty 50', numeric: true, cell: (row) => <><Pct value={row.median_rule} /> and <Pct value={row.median_nifty} /></> },
    { id: 'worst', header: 'Worst and best gap, points a year', numeric: true, cell: (row) => <>{row.worst_gap === null ? '–' : <Change kind="points" value={row.worst_gap} />} and {row.best_gap === null ? '–' : <Change kind="points" value={row.best_gap} />}</> },
  ]
  const pairColumns: Column<TrendCalmRecord['month_pairs'][number]>[] = [
    { id: 'months', header: 'Signal months', cell: (row) => `${monthPair(row.months)}${row.own ? ' (this rule)' : ''}` },
    { id: 'marked', header: 'A year, after charges and tax', numeric: true, cell: (row) => <Pct value={row.marked} /> },
    { id: 'fall', header: 'Worst fall', numeric: true, cell: (row) => <Pct value={row.worst_fall} /> },
  ]
  return (
    <Card
      title="How the rule has done"
      description={`A replay from ${formatIstDate(record.first_trade)} to ${formatIstDate(record.last_session)} with ${formatRupees(record.start_amount)}, recomputed on ${formatIstDate(page.taken_at)}.`}
    >
      <div className={styles.record}>
        <div className={styles.tiles}>
          <Tile title="Rule, after charges and tax" value={whole?.rule ?? null} fall={record.worst_fall.rule} />
          <Tile title="Nifty 50 index" value={whole?.nifty ?? null} fall={record.worst_fall.nifty} />
          <ul className={styles.warnings} aria-label="Read with these">
            {WARNINGS.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
        <p>{fellTo(record.small.worst_fall, record.small.amount, record.small.fell_to)}</p>
        <p>
          Sold and taxed on the last day, {formatRupees(record.start_amount)} became {formatRupees(record.sold.rule)} (<Pct value={record.sold.rule_pct} /> a year), against{' '}
          {formatRupees(record.sold.nifty)} (<Pct value={record.sold.nifty_pct} /> a year) in the Nifty 50 bought and sold on the same days.
        </p>
        <p>
          Charges came to {formatRupees(record.charges_before_final)} and tax to {formatRupees(record.tax_before_final)} before the final sale, and{' '}
          {formatRupees(record.charges_total)} and {formatRupees(record.tax_total)} with it. About {record.orders_a_year} orders a year.
        </p>
        <LineChart
          summary={`The rule's book and the Nifty 50 from ${formatIstDate(record.first_trade)}, month by month.`}
          points={points}
          unit="rupees"
          name="Rule"
          compare={{ name: 'Nifty 50', values: nifty }}
        />
        <p className={styles.note}>{CHART_NOTE}</p>
        <TableHeading id={`${ids}-periods`} text="A year, by period, against what picking among the same stocks adds" />
        <DataTable caption="A year, by period, against what picking among the same stocks adds" labelledBy={`${ids}-periods`} columns={labelled(periodColumns)} rows={record.periods} rowKey={(row) => row.key} stacked />
        <p className={styles.note}>
          Worst falls: rule {formatPercent(record.worst_fall.rule, { decimals: 1 })}, before charges and tax {formatPercent(record.worst_fall.gross, { decimals: 1 })}, all 100 in equal parts{' '}
          {formatPercent(record.worst_fall.basket, { decimals: 1 })}, Nifty 50 {formatPercent(record.worst_fall.nifty, { decimals: 1 })}.
        </p>
        <TableHeading id={`${ids}-years`} text={`Each calendar year: ahead of the Nifty 50 in ${record.years_ahead} of ${record.calendar_years.length}`} />
        <DataTable caption={`Each calendar year. Ahead in ${record.years_ahead} of ${record.calendar_years.length}.`} labelledBy={`${ids}-years`} columns={labelled(yearColumns)} rows={record.calendar_years} rowKey={(row) => String(row.year)} stacked />
        <TableHeading id={`${ids}-starts`} text="Starting at each review and selling, taxed, after a few years" />
        <DataTable caption="Starting at each review and selling, taxed, after a few years" labelledBy={`${ids}-starts`} columns={labelled(startColumns)} rows={record.starts} rowKey={(row) => String(row.years)} stacked />
        <TableHeading id={`${ids}-pairs`} text="The same rule reviewed in other months" />
        <DataTable caption="The same rule reviewed in other months" labelledBy={`${ids}-pairs`} columns={labelled(pairColumns)} rows={record.month_pairs} rowKey={(row) => row.months.join('-')} stacked />
        <p className={styles.note}>
          With {formatRupees(record.small.amount)} the rule made <Pct value={record.small.marked_pct} /> a year, and paid {formatRupees(record.small.charges_total)} in charges.
        </p>
        <section aria-labelledby="trendcalm-caveats" className={styles.caveats}>
          <h3 id="trendcalm-caveats" className={styles.groupTitle}>
            What this record cannot tell you
          </h3>
          <ul>
            {page.caveats.map((line) => (
              <li key={line}>{line}</li>
            ))}
            <li>{NO_EFFORT}</li>
          </ul>
        </section>
      </div>
    </Card>
  )
}

function TableHeading({ id, text }: { id: string; text: string }) {
  return (
    <h3 id={id} className={styles.tableHeading}>
      {text}
    </h3>
  )
}

/** Each cell names its column too, shown only where a stacked table hides its header row. */
function labelled<Row>(columns: readonly Column<Row>[]): Column<Row>[] {
  return columns.map((column) => ({
    ...column,
    cell: (row: Row) => (
      <>
        <span className={styles.cellLabel}>{column.header}: </span>
        {column.cell(row)}
      </>
    ),
  }))
}

function Tile({ title, value, fall }: { title: string; value: string | null; fall: string }) {
  return (
    <div className={styles.tile}>
      <p className={styles.tileTitle}>{title}</p>
      <p className={styles.tileValue}>
        <Pct value={value} /> a year
      </p>
      <p className={styles.tileFall}>Worst fall {formatPercent(fall, { decimals: 1 })}</p>
    </div>
  )
}
