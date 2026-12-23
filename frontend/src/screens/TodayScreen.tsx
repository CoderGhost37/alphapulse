import { CalendarDays } from 'lucide-react'
import { useClosing, useToday, type DayWaiting, type TodayBuy, type TodayDay, type TodaySale } from '../api/today'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { formatRupees } from '../lib/format'
import {
  SALES_ABOUT,
  VERB_TAG,
  WORDS,
  amountLine,
  buysAbout,
  comingBuysTitle,
  comingSalesTitle,
  dataLine,
  headline,
  holdingsLines,
  isSaleOrBuy,
  isTodays,
  laterLine,
  longTermTitle,
  method,
  orderLine,
  ordersHeading,
  pacingLine,
  reasons,
  rowReason,
  sharesLine,
  sinceLine,
  staleLine,
  taxLead,
  todaysOrders,
  waitLines,
  waitingText,
  type Mark,
} from './todaySentences'
import styles from './TodayScreen.module.css'

export function TodayScreen() {
  const today = useToday()
  const data = useClosing(today.data)
  return (
    <Page>
      {today.isPending && <LoadingSkeleton shapes={['summary', 'checklist']}>{WORDS.loading}</LoadingSkeleton>}
      {today.isError && <LoadFailed message={today.error.message} onRetry={() => void today.refetch()} retrying={today.isFetching} />}
      {data && data.day === null && (
        <EmptyState icon={CalendarDays} title={WORDS.noDay}>
          <p>{waitingText(data.waiting ?? 'not_built')}</p>
        </EmptyState>
      )}
      {data && data.day !== null && <Day day={data.day} waiting={today.isError ? null : data.waiting} closed={data.closed} stale={!isTodays(data, today.isError)} />}
    </Page>
  )
}

function Day({ day, waiting, closed, stale }: { day: TodayDay; waiting: DayWaiting | null; closed: boolean; stale: boolean }) {
  const orders = todaysOrders(day)
  const since = sinceLine(day.since)
  return (
    <div className={styles.day}>
      {stale && <p className={styles.banner}>{staleLine(waiting, day.trade_date, closed)}</p>}
      <header className={styles.hero}>
        <h1 className={styles.headline}>{headline(day, stale)}</h1>
        <p className={styles.sub}>{dataLine(day)}</p>
      </header>

      {orders.length > 0 && (
        <section aria-labelledby="do-today">
          <h2 id="do-today" className={styles.heading}>
            {ordersHeading(day, stale)}
          </h2>
          <div className={styles.list}>
            {orders.map((call) => (
              <Order key={call.stock.isin} call={call} day={day} stale={stale} />
            ))}
          </div>
          <p className={styles.small}>{pacingLine(day)}</p>
        </section>
      )}

      <ComingUp day={day} />

      <section aria-labelledby="holdings">
        <h2 id="holdings" className={styles.heading}>
          {WORDS.holdings}
        </h2>
        <table className={styles.list}>
          <tbody>
            {holdingsLines(day, stale).map((line) => (
              <tr key={line.label}>
                <td className={styles.cell}>
                  <b>{line.label}</b> <span className={styles.muted}>{line.detail}</span>
                </td>
                <td className={`${styles.cell} ${styles.value} tabular`}>{formatRupees(line.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      {since !== null && (
        <section aria-labelledby="since">
          <h2 id="since" className={styles.heading}>
            {WORDS.since}
          </h2>
          <p className={`${styles.list} ${styles.line}`}>{since}</p>
        </section>
      )}

      <p className={styles.note}>{method(day)}</p>
    </div>
  )
}

function Order({ call, day, stale }: { call: TodaySale | TodayBuy; day: TodayDay; stale: boolean }) {
  const tone = call.verb === 'buy' ? styles.buy : styles.sell
  return (
    <article className={styles.order} aria-label={`${VERB_TAG[call.verb]} ${call.stock.symbol}`}>
      <div className={`${styles.row} ${tone}`}>
        <span className={styles.verb}>{VERB_TAG[call.verb]}</span>
        <div className={styles.what}>
          <b className={styles.symbol}>{call.stock.symbol}</b> <span className={styles.small}>{sharesLine(call)}</span>
          <p className={styles.why}>{rowReason(call, day)}</p>
          {call.progress?.state === 'done' && <p className={styles.state}>{WORDS.done}</p>}
          {call.progress?.state === 'partly' && <p className={styles.state}>{WORDS.partly}</p>}
        </div>
        <div className={`${styles.amount} tabular`}>
          <b>{amountLine(call)}</b>
          <span className={styles.muted}>{orderLine(call, stale)}</span>
        </div>
      </div>
      <details className={styles.details}>
        <summary className={styles.summary}>{call.verb === 'buy' ? WORDS.why : WORDS.whyAndTax}</summary>
        <ul className={styles.reasons}>
          {reasons(call, day.pool).map((reason) => (
            <li key={reason.text}>
              <Marker mark={reason.mark} /> {reason.text}
            </li>
          ))}
          {call.verb !== 'buy' && <Tax call={call} />}
        </ul>
      </details>
    </article>
  )
}

const MARKS: Record<Mark, { sign: string; label: string }> = {
  for: { sign: '+', label: 'In its favour:' },
  against: { sign: '−', label: 'Against it:' },
  context: { sign: '○', label: 'Context:' },
}

function Marker({ mark }: { mark: Mark }) {
  return (
    <span className={`${styles.mark} ${styles[mark]}`}>
      <span className="sr-only">{MARKS[mark].label}</span>
      <span aria-hidden>{MARKS[mark].sign}</span>
    </span>
  )
}

function Tax({ call }: { call: TodaySale }) {
  const lead = taxLead(call)
  if (lead === null) return null
  const tax = call.tax
  return (
    <>
      <li>
        <span className={styles.mark}>₹</span> {lead}
        {tax !== null && (
          <>
            {' '}
            short-term <Change kind="inr" value={tax.short_gain} />, long-term <Change kind="inr" value={tax.long_gain} />.
          </>
        )}
      </li>
      {waitLines(call).map((line) => (
        <li key={line}>
          <span className={styles.mark}>₹</span> {line}
        </li>
      ))}
    </>
  )
}

function ComingUp({ day }: { day: TodayDay }) {
  const calls = day.calls.filter(isSaleOrBuy)
  const later = calls.filter((c) => c.order === null)
  const placed = calls.filter((c) => c.verb !== 'buy' && c.order !== null).length
  const paced = later.filter((c): c is TodaySale => c.verb !== 'buy' && c.later === 'paced')
  const young = later.filter((c): c is TodaySale => c.verb !== 'buy' && c.later === 'long_term')
  const buys = later.filter((c): c is TodayBuy => c.verb === 'buy')
  if (paced.length === 0 && young.length === 0 && buys.length === 0) return null
  return (
    <section aria-labelledby="coming-up">
      <h2 id="coming-up" className={styles.heading}>
        {WORDS.comingUp}
      </h2>
      <div className={styles.list}>
        {[
          { key: 'paced', sales: paced, title: comingSalesTitle(paced, placed) },
          { key: 'long_term', sales: young, title: longTermTitle(young) },
        ]
          .filter((group) => group.sales.length > 0)
          .map((group) => (
            <details key={group.key} className={styles.details}>
              <summary className={styles.summary}>{group.title}</summary>
              <div className={styles.expanded}>
                <p>{SALES_ABOUT}</p>
                <ul className={styles.plain}>
                  {group.sales.map((s) => (
                    <li key={s.stock.isin}>{laterLine(s, day)}</li>
                  ))}
                </ul>
              </div>
            </details>
          ))}
        {buys.length > 0 && (
          <details className={styles.details}>
            <summary className={styles.summary}>{comingBuysTitle(buys)}</summary>
            <div className={styles.expanded}>
              <p>{buysAbout(day)}</p>
              <ul className={styles.plain}>
                {buys.map((b) => (
                  <li key={b.stock.isin}>{laterLine(b, day)}</li>
                ))}
              </ul>
            </div>
          </details>
        )}
      </div>
    </section>
  )
}
