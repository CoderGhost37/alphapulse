import { CalendarDays, Clock, X } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useClosing, useToday, type DayWaiting, type Today, type TodayBuy, type TodayDay, type TodayHold, type TodaySale } from '../api/today'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { formatInr, formatIstWeekdayDate, formatRupees } from '../lib/format'
import {
  SALES_ABOUT,
  STATUS,
  VERB_TAG,
  WORDS,
  amountLine,
  buyTag,
  buysAbout,
  buysWaiting,
  closedToday,
  closingLine,
  detailLabel,
  holdLine,
  holdsValue,
  isNewStock,
  isTodays,
  laterLine,
  laterReason,
  longTermLine,
  method,
  noSalesLine,
  orderLine,
  ordersCount,
  ordersLabel,
  otherLines,
  pacedLine,
  pacingLine,
  points,
  rankLine,
  reasons,
  rowReason,
  salesHeading,
  sharesLine,
  showMore,
  sinceLine,
  slotLine,
  sourceLine,
  staleLine,
  taxHeading,
  taxLead,
  unpricedLine,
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
      {data && data.day !== null && <Day read={data} day={data.day} waiting={today.isError ? null : data.waiting} stale={!isTodays(data, today.isError)} />}
    </Page>
  )
}

/** A call the detail panel can show. */
type Pickable = TodaySale | TodayBuy | TodayHold

/** The day's calls, split the way the desk lays them out. Each list keeps the API's order, which is the rule's. */
interface Desk {
  orders: TodaySale[]
  paced: TodaySale[]
  young: TodaySale[]
  buys: TodayBuy[]
  holds: TodayHold[]
}

function deskOf(day: TodayDay): Desk {
  const sales = day.calls.filter((c): c is TodaySale => c.verb === 'sell' || c.verb === 'trim')
  return {
    orders: sales.filter((s) => s.order !== null),
    paced: sales.filter((s) => s.order === null && s.later === 'paced'),
    young: sales.filter((s) => s.order === null && s.later === 'long_term'),
    buys: day.calls.filter((c): c is TodayBuy => c.verb === 'buy'),
    holds: day.calls.filter((c): c is TodayHold => c.verb === 'hold'),
  }
}

/** Phone under 760px, wide from 1280px, where the detail panel gets a column of its own. */
type Layout = 'phone' | 'medium' | 'wide'

function layoutNow(): Layout {
  return window.innerWidth < 760 ? 'phone' : window.innerWidth >= 1280 ? 'wide' : 'medium'
}

function onResize(listener: () => void): () => void {
  window.addEventListener('resize', listener)
  return () => window.removeEventListener('resize', listener)
}

/** How many buys show before "Show N more". */
const SHOWN_BUYS: Record<Layout, number> = { phone: 2, medium: 8, wide: 8 }

/** What a row needs to select its call and, on a narrow screen, to open the detail under itself. */
interface Picker {
  isin: string | null
  inline: boolean
  choose: (isin: string) => void
  detail: ReactNode
}

function Day({ read, day, waiting, stale }: { read: Today; day: TodayDay; waiting: DayWaiting | null; stale: boolean }) {
  const layout = useSyncExternalStore(onResize, layoutNow)
  const desk = deskOf(day)
  const picks: Pickable[] = [...desk.orders, ...desk.paced, ...desk.young, ...desk.buys, ...desk.holds]
  const [chosen, setChosen] = useState<string | null>(null)
  const wide = layout === 'wide'
  const first = desk.orders[0] ?? desk.buys[0] ?? picks[0] ?? null
  const selected = picks.find((c) => c.stock.isin === chosen) ?? (wide ? first : null)
  const isin = selected?.stock.isin ?? null

  const close = () => {
    const opener = isin
    setChosen(null)
    if (opener !== null) document.querySelector<HTMLButtonElement>(`[data-isin="${opener}"]`)?.focus()
  }
  const detail = selected && <Detail call={selected} day={day} stale={stale} onClose={wide ? null : close} />
  const picker: Picker = {
    isin,
    inline: !wide,
    choose: (next) => setChosen(!wide && next === isin ? null : next),
    detail,
  }

  const phone = layout === 'phone'
  const since = sinceLine(day.since)
  const unpriced = unpricedLine(day)
  const closing = !stale || closedToday(read) ? closingLine(read) : null
  const waitingSales = <SalesWaiting desk={desk} day={day} picker={picker} folded={phone} />
  const hold = <Holds desk={desk} day={day} picker={picker} folded={phone} />
  const how = (
    <details className={styles.fold}>
      <summary className={styles.foldSummary}>{WORDS.howItWorks}</summary>
      <div className={styles.foldBody}>
        <p>{method(day)}</p>
      </div>
    </details>
  )

  return (
    <div className={styles.day}>
      {stale && <p className={styles.banner}>{staleLine(waiting, day.trade_date, read.closed)}</p>}
      <header className={styles.header}>
        <div className={styles.titleLine}>
          <h1 className={styles.title}>{WORDS.page}</h1>
          <span className={styles.date}>{formatIstWeekdayDate(day.trade_date)}</span>
        </div>
        <p className={styles.source}>{sourceLine(day)}</p>
        {closing !== null && (
          <p className={styles.closing}>
            <Clock size={16} aria-hidden />
            {closing}
          </p>
        )}
      </header>

      <dl className={styles.summary}>
        <div>
          <dt>{ordersLabel(day, stale)}</dt>
          <dd className={styles.counts}>{ordersCount(day)}</dd>
        </div>
        <div>
          <dt>{WORDS.slot}</dt>
          <dd className="tabular">{slotLine(day)}</dd>
        </div>
        <div>
          <dt>{WORDS.freed}</dt>
          <dd className="tabular">{formatRupees(day.freed_cash)}</dd>
          <dd className={styles.note}>{WORDS.freedNote}</dd>
        </div>
        <div>
          <dt>{WORDS.stockValue}</dt>
          <dd className="tabular">{formatRupees(day.stock_value)}</dd>
          {unpriced !== null && <dd className={styles.note}>{unpriced}</dd>}
        </div>
      </dl>

      <div className={wide ? styles.withPanel : undefined}>
        <div className={styles.main}>
          <div className={styles.desk}>
            <div className={styles.stack}>
              <Sales desk={desk} day={day} stale={stale} picker={picker} />
              {!phone && waitingSales}
            </div>
            <Buys desk={desk} day={day} picker={picker} shown={SHOWN_BUYS[layout]} />
          </div>
          {phone ? (
            <div className={styles.folds}>
              {waitingSales}
              {hold}
              {how}
            </div>
          ) : (
            hold
          )}
          {since !== null && (
            <Card title={WORDS.since}>
              <p className={styles.text}>{since}</p>
            </Card>
          )}
          {!phone && how}
        </div>
        {wide && selected && <aside className={styles.panel} aria-label={WORDS.details}>{detail}</aside>}
      </div>
    </div>
  )
}

/** A row that selects its call; on a narrow screen the detail opens right after it. */
function Row({ call, picker, className, children }: { call: Pickable; picker: Picker; className: string; children: ReactNode }) {
  const pressed = picker.isin === call.stock.isin
  return (
    <>
      <li>
        <button type="button" className={className} aria-pressed={pressed} data-isin={call.stock.isin} onClick={() => picker.choose(call.stock.isin)}>
          {children}
        </button>
      </li>
      {pressed && picker.inline && <li className={styles.inline}>{picker.detail}</li>}
    </>
  )
}

function Sales({ desk, day, stale, picker }: { desk: Desk; day: TodayDay; stale: boolean; picker: Picker }) {
  return (
    <Card title={salesHeading(day, stale)} description={WORDS.marketOrders} className={`${styles.card} ${styles.sells}`}>
      {desk.orders.length === 0 ? (
        <p className={styles.text}>{noSalesLine(day, stale)}</p>
      ) : (
        <div className={styles.rows}>
          <div className={`${styles.saleRow} ${styles.head}`} aria-hidden>
            <span>{WORDS.stock}</span>
            <span>{WORDS.shares}</span>
            <span className={styles.num}>{WORDS.amount}</span>
            <span>{WORDS.status}</span>
          </div>
          <ul className={styles.list}>
            {desk.orders.map((call) => (
              <Row key={call.stock.isin} call={call} picker={picker} className={styles.saleRow}>
                <span className={styles.symbol}>
                  {call.verb === 'trim' && <span className={styles.tag}>{VERB_TAG.trim}</span>}
                  {call.verb === 'trim' && ' '}
                  {call.stock.symbol}
                </span>{' '}
                <span>{sharesLine(call)}</span>{' '}
                <span className={styles.num}>{amountLine(call)}</span>{' '}
                <span className={styles[call.progress?.state ?? 'open']}>{STATUS[call.progress?.state ?? 'open']}</span>
              </Row>
            ))}
          </ul>
        </div>
      )}
      <p className={styles.small}>{pacingLine(day)}</p>
    </Card>
  )
}

function SalesWaiting({ desk, day, picker, folded }: { desk: Desk; day: TodayDay; picker: Picker; folded: boolean }) {
  const { paced, young, orders } = desk
  const count = paced.length + young.length
  if (count === 0) return null
  const body = (
    <>
      {paced.length > 0 && (
        <div className={styles.group}>
          <p className={styles.small}>{pacedLine(paced, orders.length)}</p>
          <ul className={styles.names}>
            {paced.map((call) => (
              <Row key={call.stock.isin} call={call} picker={picker} className={styles.name}>
                {call.stock.symbol}
              </Row>
            ))}
          </ul>
        </div>
      )}
      {young.length > 0 && (
        <div className={styles.group}>
          <p className={styles.small}>{longTermLine(young)}</p>
          <ul className={styles.list}>
            {young.map((call) => (
              <Row key={call.stock.isin} call={call} picker={picker} className={styles.waitRow}>
                {laterLine(call, day)}
              </Row>
            ))}
          </ul>
        </div>
      )}
    </>
  )
  if (folded) return <Fold title={WORDS.salesWaiting} count={count}>{body}</Fold>
  return (
    <Card title={WORDS.salesWaiting} description={SALES_ABOUT} actions={<span className={styles.count}>{count}</span>} className={`${styles.card} ${styles.waiting}`}>
      {body}
    </Card>
  )
}

function Buys({ desk, day, picker, shown }: { desk: Desk; day: TodayDay; picker: Picker; shown: number }) {
  const [all, setAll] = useState(false)
  const { buys } = desk
  const waiting = buysWaiting(buys)
  const rows = all ? buys : buys.slice(0, shown)
  return (
    <Card
      title={WORDS.whatToBuy}
      description={WORDS.buysKey}
      actions={waiting !== null && <span className={styles.waitTag}>{waiting}</span>}
      className={`${styles.card} ${styles.buys}`}
    >
      {buys.length === 0 ? (
        <p className={styles.text}>{WORDS.nothingToBuy}</p>
      ) : (
        <div className={styles.rows}>
          <div className={`${styles.buyRow} ${styles.head}`} aria-hidden>
            <span>#</span>
            <span>{WORDS.stock}</span>
            <span className={styles.num}>{WORDS.limit}</span>
            <span className={styles.num}>{WORDS.cost}</span>
          </div>
          <ul className={styles.list}>
            {rows.map((call, i) => (
              <Row key={call.stock.isin} call={call} picker={picker} className={`${styles.buyRow} ${call.order !== null ? styles.ordered : ''}`}>
                <span className={`${styles.muted} ${styles.num}`}>{i + 1}.</span>{' '}
                <span className={styles.stock}>
                  <span className={styles.symbol}>{call.stock.symbol}</span>{' '}
                  <span className={isNewStock(call) ? styles.newTag : styles.tag}>{buyTag(call)}</span>{' '}
                  <span className={styles.sub}>{rankLine(call.facts)}</span>
                </span>{' '}
                {call.order === null ? (
                  <span className={styles.reason}>{laterReason(call, day)}</span>
                ) : (
                  <>
                    <span className={`${styles.num} tabular`}>{formatInr(call.order.limit)}</span>{' '}
                    <span className={styles.num}>
                      {amountLine(call)}{' '}
                      <span className={styles.sub}>{sharesLine(call)}</span>
                    </span>
                  </>
                )}
              </Row>
            ))}
          </ul>
          {buys.length > shown && (
            <button type="button" className={styles.more} aria-expanded={all} onClick={() => setAll(!all)}>
              {all ? WORDS.showFewer : showMore(buys.length - shown)}
            </button>
          )}
        </div>
      )}
      <p className={styles.small}>{buysAbout(day)}</p>
    </Card>
  )
}

function Holds({ desk, day, picker, folded }: { desk: Desk; day: TodayDay; picker: Picker; folded: boolean }) {
  const { holds } = desk
  const others = otherLines(day)
  if (holds.length === 0 && others.length === 0) return null
  const body = (
    <>
      {holds.length > 0 && (
        <ul className={styles.holdNames}>
          {holds.map((call) => (
            <Row key={call.stock.isin} call={call} picker={picker} className={styles.name}>
              {call.stock.symbol}
            </Row>
          ))}
        </ul>
      )}
      {others.length > 0 && (
        <ul className={styles.others}>
          {others.map((line) => (
            <li key={line.label}>
              <b>{line.label}</b> <span className={styles.muted}>{line.detail}</span> <span className={`${styles.value} tabular`}>{formatRupees(line.value)}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  )
  if (folded) return <Fold title={WORDS.hold} count={holds.length}>{body}</Fold>
  return (
    <section aria-labelledby="hold" className={styles.hold}>
      <h2 id="hold" className={styles.holdTitle}>
        {WORDS.hold} <span className={styles.count}>{holds.length}</span>
      </h2>
      {holds.length > 0 && <span className={`${styles.holdValue} tabular`}>{formatRupees(holdsValue(holds))}</span>}
      {body}
    </section>
  )
}

function Fold({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  return (
    <details className={styles.fold}>
      <summary className={styles.foldSummary}>
        {title} <span className={styles.count}>{count}</span>
      </summary>
      <div className={styles.foldBody}>{children}</div>
    </details>
  )
}

/** One call in full: what to do, the score's parts, and for a sale its tax. */
function Detail({ call, day, stale, onClose }: { call: Pickable; day: TodayDay; stale: boolean; onClose: (() => void) | null }) {
  useEffect(() => {
    if (onClose === null) return
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [onClose])
  const tone = call.verb === 'buy' ? styles.buy : call.verb === 'hold' ? styles.held : styles.sell
  return (
    <section className={styles.detail} aria-label={detailLabel(call.stock.symbol)}>
      <div className={styles.detailHead}>
        <div>
          <h3 className={styles.detailSymbol}>{call.stock.symbol}</h3>
          <p className={styles.muted}>{call.stock.name}</p>
        </div>
        {onClose !== null && (
          <button type="button" className={styles.close} aria-label={WORDS.close} onClick={onClose}>
            <X size={18} aria-hidden />
          </button>
        )}
      </div>
      {call.verb === 'hold' ? (
        <p className={tone}>
          <span className={styles.verb}>{WORDS.hold}</span> {holdLine(call)}
        </p>
      ) : (
        <div className={styles.order}>
          <p className={tone}>
            <span className={styles.verb}>{VERB_TAG[call.verb]}</span> {call.order === null ? laterReason(call, day) : sharesLine(call)}
          </p>
          {call.order !== null && (
            <p className={styles.muted}>
              {orderLine(call, stale)} · {amountLine(call)}
            </p>
          )}
          {call.progress?.state === 'done' && <p className={styles.state}>{WORDS.done}</p>}
          {call.progress?.state === 'partly' && <p className={styles.state}>{WORDS.partly}</p>}
          <p className={styles.text}>{rowReason(call, day)}</p>
        </div>
      )}
      <div className={styles.part}>
        <h4 className={styles.partTitle}>{WORDS.why}</h4>
        <ul className={styles.reasons}>
          {reasons(call, day.pool).map((reason) => (
            <li key={reason.text}>
              {reason.reading !== undefined && (
                <span className={styles.scoreLine}>
                  <b>{WORDS[reason.reading]}</b>
                  <b className={`${styles.points} ${styles[reason.mark]} tabular`}>{points(call.facts[reason.reading])}</b>
                </span>
              )}
              <span>
                {reason.reading === undefined && <Marker mark={reason.mark} />} {reason.text}
              </span>
            </li>
          ))}
        </ul>
      </div>
      {call.verb !== 'buy' && call.verb !== 'hold' && <Tax call={call} />}
    </section>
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
  const waits = waitLines(call)
  if (lead === null && waits.length === 0) return null
  const tax = call.tax
  return (
    <div className={styles.part}>
      <h4 className={styles.partTitle}>{taxHeading(call)}</h4>
      <ul className={styles.reasons}>
        {lead !== null && (
          <li>
            <span>
              <span className={styles.mark}>₹</span> {lead}
              {tax !== null && (
                <>
                  {' '}
                  short-term <Change kind="inr" value={tax.short_gain} />, long-term <Change kind="inr" value={tax.long_gain} />.
                </>
              )}
            </span>
          </li>
        )}
        {waits.map((line) => (
          <li key={line}>
            <span>
              <span className={styles.mark}>₹</span> {line}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}
