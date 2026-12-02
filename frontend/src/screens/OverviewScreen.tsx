import { AlertTriangle, CheckCircle2, LayoutDashboard } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import {
  useOverview,
  type Overview,
  type OverviewAllowance,
  type OverviewFreshness,
  type OverviewFundRule,
  type OverviewIndex,
  type OverviewLargest,
  type OverviewNextSteps,
  type OverviewSectors,
  type OverviewTrendCalmRule,
  type OverviewUnvouched,
  type OverviewWhere,
} from '../api/overview'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { BarList } from '../components/BarList'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { LineChart } from '../components/LineChart'
import { LoadFailed } from '../components/LoadFailed'
import { Meter } from '../components/Meter'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { RingChart } from '../components/RingChart'
import { formatAboutInr, formatInr, formatIstDate, formatIstMonth, formatRupees, formatShares } from '../lib/format'
import {
  ALL_DONE,
  WORDS,
  CASH_UNKNOWN,
  CHECK_ON_TODAY,
  FRESH_SOURCES,
  FUND_RECORD,
  FUND_RULE,
  GAIN_LABEL,
  INDEX_ABOUT,
  INDEX_DETAIL,
  TWIN_GAIN_LABEL,
  KIND_COLOUR,
  KIND_LABEL,
  NOTHING_HELD,
  NOTHING_SOON,
  NO_STOCKS,
  NOT_AVAILABLE,
  NO_FUND_LIST,
  ONE_POINT,
  TREND_CALM_RULE,
  aboveLine,
  allowanceAbout,
  allowanceLine,
  asOfLine,
  cashLine,
  chartShortLine,
  freshDay,
  freshState,
  heavyLine,
  fixLink,
  formatUnits,
  heldLine,
  holdingsMarkName,
  indexDatesLine,
  indexHeadline,
  indexSummary,
  leftOutLine,
  missingSalesLine,
  unknownLotsLine,
  nextListLine,
  trendCalmNextLine,
  trendCalmStartedLine,
  pricedOnlyLine,
  recordSummary,
  ringSummary,
  shortLine,
  soonLine,
  stalePriceLines,
  stepsLeftLine,
  trendCalmRecordLine,
  unknownListsLine,
  unreadableListsLine,
  unpricedLine,
  unvouchedLines,
} from './overviewSentences'
import { ACTION_TAG, nextStepLine, waitingNote } from './pickSentences'
import styles from './OverviewScreen.module.css'

export function OverviewScreen() {
  const overview = useOverview()
  const data = overview.data
  return (
    <Page>
      <PageHeader title={WORDS.page} description={data ? asOfLine(data.as_of) : undefined} />
      {overview.isPending && <LoadingSkeleton shapes={['checklist', 'chart', 'allocation', 'summary', 'list', 'table', 'summary', 'list']} layoutClassName={styles.grid}>{WORDS.loading}</LoadingSkeleton>}
      {overview.isError && <LoadFailed message={overview.error.message} onRetry={() => void overview.refetch()} retrying={overview.isFetching} />}
      {data && <Cards overview={data} stale={overview.isRefetching ? 'refreshing' : overview.isRefetchError ? 'failed' : null} />}
    </Page>
  )
}

function Cards({ overview, stale }: { overview: Overview; stale: 'refreshing' | 'failed' | null }) {
  const empty = overview.where.reason === null && overview.where.slices.length === 0 && overview.where.unpriced.length === 0
  return (
    <>
      {empty && (
        <EmptyState icon={LayoutDashboard} title={WORDS.noHoldings}>
          <p>{WORDS.noHoldingsBody}</p>
        </EmptyState>
      )}
      <div className={styles.grid}>
        <NextStepsCard steps={overview.next_steps} stale={stale} />
        <IndexCard index={overview.index} />
        <WhereCard where={overview.where} />
        <AllowanceCard allowance={overview.allowance} />
        <SectorsCard sectors={overview.sectors} holdsAnything={overview.where.slices.length > 0} />
        <LargestCard largest={overview.largest} />
        <section className={styles.rules} aria-label={WORDS.rules}>
          <FundRuleCard rule={overview.fund_picks} asOf={overview.as_of} />
          <TrendCalmCard rule={overview.trend_calm} />
        </section>
        <FreshnessCard freshness={overview.freshness} />
      </div>
    </>
  )
}

function More({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className={styles.more}>
      {children}
    </Link>
  )
}

function UnvouchedNote({ items, lots = false }: { items: readonly OverviewUnvouched[]; lots?: boolean }) {
  if (items.length === 0) return null
  const fixes = (['alerts', 'portfolio'] as const).filter((fix) => items.some((item) => (item.fix ?? 'portfolio') === fix))
  return (
    <>
      {unvouchedLines(items, lots).map((line) => (
        <p key={line} className={styles.attention}>
          {line}
        </p>
      ))}
      {fixes.map((fix) => (
        <More key={fix} to={fixLink(fix).to}>
          {fixLink(fix).text}
        </More>
      ))}
    </>
  )
}

function Reason({ text }: { text: string }) {
  return <p className={styles.reason}>{text}</p>
}

function NextStepsCard({ steps, stale }: { steps: OverviewNextSteps; stale: 'refreshing' | 'failed' | null }) {
  let body: ReactNode
  // A step shown from an earlier read may be one he has since placed, so none shows until a
  // fresh read arrives.
  if (stale === 'refreshing') body = <p role="status" className={styles.text}>{WORDS.refreshingSteps}</p>
  else if (stale === 'failed') body = <Reason text={WORDS.stepsUnrefreshed} />
  else if (steps.reason !== null) body = <Reason text={steps.reason} />
  else if (steps.month === null) body = <p className={styles.text}>{NO_FUND_LIST}</p>
  else if (!steps.has_plan) body = <p className={styles.text}>{waitingNote(steps.waiting) ?? WORDS.noPlan}</p>
  else if (steps.left === 0) body = <p className={styles.text}>{ALL_DONE}</p>
  else
    body = (
      <>
        <p className={styles.badgeLine}>
          <span className={styles.badge}>{stepsLeftLine(steps.left, steps.total)}</span>
        </p>
        <ol className={styles.steps}>
          {steps.steps.map((step) => (
            <li key={step.isin} className={styles.step}>
              <span className={styles.stepName}>
                <strong>{step.name}</strong>
                <span className={styles.small}>{ACTION_TAG[step.action]}</span>
              </span>
              {step.check ? (
                <span className={styles.stepSize}>
                  <Link to="/" className={styles.more}>
                    {CHECK_ON_TODAY}
                  </Link>
                </span>
              ) : (
                <span className={styles.stepSize}>
                  <strong className="tabular">{formatAboutInr(step.amount)}</strong>
                  <span className={styles.small}>{nextStepLine(step.action, step.shares, step.part_done)}</span>
                </span>
              )}
            </li>
          ))}
        </ol>
      </>
    )
  return (
    <Card title={WORDS.nextSteps} description={WORDS.nextStepsAbout} className={styles.card}>
      {body}
      <More to="/">{WORDS.fullPlan}</More>
    </Card>
  )
}

function IndexCard({ index }: { index: OverviewIndex }) {
  const left = index.left_out ? leftOutLine(index.left_out.count, index.left_out.value, index.left_out.unpriced) : null
  const short = shortLine(index)
  const dates = indexDatesLine(index)
  const fix = index.fix === null ? null : fixLink(index.fix)
  return (
    <Card title={WORDS.index} description={INDEX_ABOUT} className={styles.card}>
      {index.reason !== null ? (
        <>
          <Reason text={index.reason} />
          {fix && <More to={fix.to}>{fix.text}</More>}
        </>
      ) : (
        <>
          <p className={styles.headline}>{indexHeadline(index)}</p>
          {dates && <p className={styles.small}>{dates}</p>}
          {stalePriceLines(index).map((line) => (
            <p key={line} className={styles.attention}>
              {line}
            </p>
          ))}
          {short && <p className={styles.small}>{short}</p>}
          <dl className={styles.figures}>
            <div>
              <dt>{GAIN_LABEL}</dt>
              <dd>{index.gain !== null && <Change kind="inr" value={index.gain} />}</dd>
            </div>
            <div>
              <dt>{TWIN_GAIN_LABEL}</dt>
              <dd>{index.twin_gain !== null && <Change kind="inr" value={index.twin_gain} />}</dd>
            </div>
            <div>
              <dt>{WORDS.putIn}</dt>
              <dd className="tabular">{formatRupees(index.put_in)}</dd>
            </div>
          </dl>
          {index.points.length > 0 && index.value !== null && (
            <LineChart
              summary={indexSummary(index)}
              points={index.points.map((point) => ({
                label: formatIstMonth(point.day),
                value: point.twin,
              }))}
              unit="₹"
              name={WORDS.indexLine}
              compare={{ name: WORDS.putIn, values: index.points.map((point) => point.put_in) }}
              mark={{ name: holdingsMarkName(index.value_as_of), value: index.value }}
              height={104}
              format={formatRupees}
            />
          )}
          {chartShortLine(index) && <p className={styles.small}>{chartShortLine(index)}</p>}
          <p className={styles.small}>{ONE_POINT}</p>
          <details className={styles.detail}>
            <summary>{WORDS.compares}</summary>
            <p className={styles.small}>{INDEX_DETAIL}</p>
          </details>
        </>
      )}
      {left && <p className={styles.small}>{left}</p>}
      <More to="/portfolio">{WORDS.seeHoldings}</More>
    </Card>
  )
}

function AllowanceCard({ allowance }: { allowance: OverviewAllowance }) {
  const { allowance: whole, used, left } = allowance
  const above = allowance.above === null ? null : aboveLine(allowance.above)
  const missing = missingSalesLine(allowance.missing_sales)
  const unknown = unknownLotsLine(allowance.soon_unknown)
  return (
    <Card title={WORDS.allowance} description={WORDS.allowanceAbout} className={styles.card}>
      {allowance.reason !== null || whole === null || used === null || left === null ? (
        <Reason text={allowance.reason ?? WORDS.allowanceUnread} />
      ) : (
        <>
          <p className={`${styles.allowance} tabular`}>{allowanceLine(used, whole, left)}</p>
          <Meter label={WORDS.allowanceUsed} value={used} max={whole} valueText={allowanceLine(used, whole, left)} />
          {above && <p className={styles.text}>{above}</p>}
        </>
      )}
      {missing && <p className={styles.attention}>{missing}</p>}
      {allowance.profile_note && <p className={styles.small}>{allowance.profile_note}</p>}
      <p className={styles.small}>{allowanceAbout(allowance.financial_year)}</p>
      <h3 className={styles.subhead}>{WORDS.soon}</h3>
      {allowance.soon === null ? (
        <p className={styles.text}>{allowance.soon_reason ?? WORDS.lotsUnread}</p>
      ) : allowance.soon.length === 0 ? (
        <p className={styles.text}>{NOTHING_SOON}</p>
      ) : (
        <ul className={styles.rows}>
          {allowance.soon.map((lot, at) => (
            <li key={`${lot.name}-${lot.long_term_on}-${at}`} className={styles.row}>
              <span>
                <strong className="tabular">{formatIstDate(lot.long_term_on)}</strong> · {soonLine(lot.name, lot.units ? formatUnits(lot.quantity) : formatShares(lot.quantity))}
              </span>
              <Change kind="inr" value={lot.gain} />
            </li>
          ))}
        </ul>
      )}
      {unknown && <p className={styles.small}>{unknown}</p>}
      <UnvouchedNote items={allowance.unvouched} lots />
      <More to="/portfolio/tax">{WORDS.tax}</More>
    </Card>
  )
}

function WhereCard({ where }: { where: OverviewWhere }) {
  const unpriced = unpricedLine(where.unpriced)
  const lists = where.reason === null ? unknownListsLine(where.fund_list_known || where.fund_list_unreadable, where.trend_calm_known || where.trend_calm_unreadable) : null
  const unreadable = where.reason === null ? unreadableListsLine(where.fund_list_unreadable, where.trend_calm_unreadable) : null
  return (
    <Card title={WORDS.where} description={WORDS.whereAbout} className={styles.card}>
      {where.reason !== null ? (
        <Reason text={where.reason} />
      ) : where.slices.length === 0 ? (
        <p className={styles.text}>{NOTHING_HELD}</p>
      ) : (
        <RingChart
          summary={ringSummary(where.slices)}
          slices={where.slices.map((slice) => ({ key: slice.kind, label: KIND_LABEL[slice.kind], percent: slice.percent, amount: formatRupees(slice.value), colour: KIND_COLOUR[slice.kind] }))}
          centre={{ value: formatInr(where.total, { compact: true }), label: WORDS.inAll }}
        />
      )}
      {where.cash !== null && where.cash_on !== null && <p className={styles.text}>{cashLine(where.cash, where.cash_on)}</p>}
      {unpriced && <p className={styles.small}>{unpriced}</p>}
      {lists && <p className={styles.small}>{lists}</p>}
      {unreadable && <p className={styles.attention}>{unreadable}</p>}
      {where.cash_unknown && <p className={styles.small}>{CASH_UNKNOWN}</p>}
      <UnvouchedNote items={where.unvouched} />
      <More to="/portfolio">{WORDS.seeHoldings}</More>
    </Card>
  )
}

function SectorsCard({ sectors, holdsAnything }: { sectors: OverviewSectors; holdsAnything: boolean }) {
  const unpriced = pricedOnlyLine('stocks', sectors.unpriced)
  return (
    <Card title={WORDS.sectors} description={WORDS.sectorsAbout} className={styles.card}>
      {sectors.reason !== null ? (
        <Reason text={sectors.reason} />
      ) : sectors.bars.length === 0 ? (
        <p className={styles.text}>{holdsAnything ? NO_STOCKS : NOTHING_HELD}</p>
      ) : (
        <>
          {sectors.heavy && (
            <p className={styles.attention}>
              <AlertTriangle size={14} aria-hidden /> {heavyLine(sectors.heavy.label, sectors.heavy.percent)}
            </p>
          )}
          <BarList
            label={WORDS.sectors}
            items={sectors.bars.map((bar) => ({ key: bar.label, label: bar.label, percent: bar.percent, detail: formatRupees(bar.value) }))}
          />
        </>
      )}
      {unpriced && <p className={styles.small}>{unpriced}</p>}
      <UnvouchedNote items={sectors.unvouched} />
      <More to="/portfolio">{WORDS.seeHoldings}</More>
    </Card>
  )
}

function LargestCard({ largest }: { largest: OverviewLargest }) {
  const unpriced = pricedOnlyLine('holdings', largest.unpriced)
  return (
    <Card title={WORDS.largest} description={WORDS.largestAbout} className={styles.card}>
      {largest.reason !== null ? (
        <Reason text={largest.reason} />
      ) : largest.holdings.length === 0 ? (
        <p className={styles.text}>{NOTHING_HELD}</p>
      ) : (
        <BarList
          label={WORDS.largest}
          items={largest.holdings.map((holding) => ({
            key: holding.key,
            label: holding.label,
            percent: holding.percent,
            detail: holding.gain === null ? <span className={styles.small}>{holding.no_lots ? WORDS.noLots : WORDS.noGain}</span> : <Change kind="inr" value={holding.gain} />,
          }))}
        />
      )}
      {unpriced && <p className={styles.small}>{unpriced}</p>}
      <UnvouchedNote items={largest.unvouched} />
      <More to="/portfolio">{WORDS.seeHoldings}</More>
    </Card>
  )
}

function RuleLines({ what, next, held, record }: { what: string; next: string; held: string; record: ReactNode }) {
  return (
    <dl className={styles.ruleLines}>
      <div>
        <dt>{WORDS.ruleWhat}</dt>
        <dd>{what}</dd>
      </div>
      <div>
        <dt>{WORDS.ruleNext}</dt>
        <dd>{next}</dd>
      </div>
      <div>
        <dt>{WORDS.ruleHeld}</dt>
        <dd>{held}</dd>
      </div>
      <div>
        <dt>{WORDS.ruleRecord}</dt>
        <dd>{record}</dd>
      </div>
    </dl>
  )
}

function FundRuleCard({ rule, asOf }: { rule: OverviewFundRule; asOf: string }) {
  return (
    <Card title={WORDS.fundPicks} className={styles.card}>
      {rule.reason !== null || rule.month === null || rule.next_due === null ? (
        <RuleLines what={FUND_RULE} next={rule.reason ?? NOT_AVAILABLE} held={NOT_AVAILABLE} record={FUND_RECORD} />
      ) : (
        <RuleLines what={FUND_RULE} next={nextListLine(rule.month, rule.next_due, asOf)} held={heldLine(rule.held, rule.size ?? 25)} record={FUND_RECORD} />
      )}
      <More to="/picks">{WORDS.seeFundPicks}</More>
    </Card>
  )
}

function TrendCalmCard({ rule }: { rule: OverviewTrendCalmRule }) {
  return (
    <Card title={WORDS.trendCalm} className={styles.card}>
      {rule.reason !== null || rule.next_trade === null ? (
        <>
          <p className={styles.text}>{TREND_CALM_RULE}</p>
          <p className={styles.reason}>
            {NOT_AVAILABLE} {rule.reason}
          </p>
        </>
      ) : (
        <RuleLines
          what={TREND_CALM_RULE}
          next={[trendCalmNextLine(rule), trendCalmStartedLine(rule.started)].filter((line) => line !== null).join(' ')}
          held={heldLine(rule.held, rule.size ?? 20)}
          record={
            <>
              {trendCalmRecordLine(rule.rule_a_year, rule.nifty_a_year, rule.rule_worst_fall, rule.nifty_worst_fall)}
              {rule.chart.length > 1 && (
                <LineChart
                  summary={recordSummary(rule.chart[0]!.day, rule.chart[rule.chart.length - 1]!.day)}
                  points={rule.chart.map((point) => ({ label: formatIstMonth(point.day), value: point.rule }))}
                  unit="₹"
                  name={WORDS.trendCalm}
                  compare={{ name: WORDS.nifty, values: rule.chart.map((point) => point.nifty) }}
                  height={150}
                  format={formatRupees}
                />
              )}
            </>
          }
        />
      )}
      <More to="/trend-20">{WORDS.seeTrendCalm}</More>
    </Card>
  )
}

function FreshnessCard({ freshness }: { freshness: OverviewFreshness }) {
  const sources = (Object.keys(FRESH_SOURCES) as (keyof typeof FRESH_SOURCES)[]).map((key) => ({ key, fresh: freshness[key] }))
  return (
    <Card title={WORDS.fresh} description={WORDS.freshAbout} className={styles.card}>
      {freshness.reason !== null ? (
        <Reason text={freshness.reason} />
      ) : (
        <ul className={styles.rows}>
          {sources.map(({ key, fresh }) =>
            fresh === null ? null : (
              <li key={key} className={styles.row}>
                <span className={styles.source}>
                  {fresh.fresh ? <CheckCircle2 size={14} className={styles.ok} aria-hidden /> : <AlertTriangle size={14} className={styles.warn} aria-hidden />}
                  {FRESH_SOURCES[key]}
                </span>
                <span className={styles.freshFigures}>
                  <span className="tabular">{freshDay(key, fresh)}</span>
                  <span className={fresh.fresh ? styles.small : styles.warnText}>{freshState(key, fresh, freshness.groww?.day ?? null)}</span>
                </span>
              </li>
            ),
          )}
        </ul>
      )}
      <More to="/settings/system">{WORDS.system}</More>
    </Card>
  )
}
