import { CalendarDays, Clock, X } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useLiveView, type LiveView } from '../api/live'
import { useClosing, useToday, type DayWaiting, type Today, type TodayBuy, type TodayDay, type TodayHold, type TodayMarket, type TodaySale } from '../api/today'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { Input } from '../components/ui/input'
import { liveAlerts } from '../lib/liveAlerts'
import { isStale, priceLabel, type Shown } from '../lib/shownPrice'
import { type ChangeBetween, formatInr, formatIstWeekdayDate, formatRupees } from '../lib/format'
import { LiveAlertsCard } from './LiveAlertsCard'
import {
  REGIME,
  SALES_ABOUT,
  STATUS,
  VERB_TAG,
  WORDS,
  LIST_HOLDS,
  buyVerdict,
  buysNowLine,
  priceNow,
  VERDICT,
  holdWorthNow,
  sinceClose,
  sinceCloseAbout,
  sinceCloseWords,
  verdictAbout,
  watchedNames,
  allocate,
  allottedAmount,
  allottedLine,
  amountLine,
  atrLine,
  breadthLine,
  buyExitLine,
  buyLongTerm,
  buyTag,
  buysAbout,
  buysWaiting,
  cashLine,
  closedToday,
  closingLine,
  detailLabel,
  exitLine,
  exitShort,
  holdLine,
  holdTaxLine,
  holdTaxShort,
  holdsValue,
  isNewStock,
  isTodays,
  laterLine,
  limitLine,
  laterReason,
  longTermLine,
  method,
  niftyLine,
  noSalesLine,
  orderLine,
  ordersCount,
  ordersLabel,
  otherLines,
  pacedLine,
  parseCash,
  rankLine,
  reasons,
  regimeMeaning,
  rowReason,
  saleShortLine,
  saleTaxShort,
  salesHeading,
  salesRule,
  sharesLine,
  showMore,
  sinceLine,
  sizeLine,
  slotLine,
  slotsTakenLine,
  sourceLine,
  staleLine,
  taxHeading,
  taxLead,
  unpricedLine,
  vixLine,
  waitLines,
  waitingText,
  type Allocation,
  type Allotted,
  type Mark,
  type Verdict,
  placeBuyWhen,
  buyWhen,
  placeWhen,
  saleWhen,
  sellPriceLine,
  sellWhen,
  stopAbout,
  stopLossAmount,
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

/** What the feed says of a call now. None of it changes the call. */
interface Now {
  view: LiveView
  price: (call: TodaySale | TodayBuy | TodayHold) => Shown
  verdict: (call: TodayBuy) => Verdict | null
  /** How far the price is from the close the call was made at, null when that says nothing. */
  move: (call: TodaySale | TodayBuy) => ChangeBetween | null
  worth: (call: TodayHold) => string | null
}

/** What a row needs to select its call and, on a narrow screen, to open the detail under itself. */
interface Picker {
  isin: string | null
  inline: boolean
  choose: (isin: string) => void
  detail: ReactNode
}

function Day({ read, day, waiting, stale }: { read: Today; day: TodayDay; waiting: DayWaiting | null; stale: boolean }) {
  const layout = useSyncExternalStore(onResize, layoutNow)
  const view = useLiveView(read.opens_at !== null && read.closes_at !== null ? { opens_at: read.opens_at, closes_at: read.closes_at } : null)
  const now: Now = {
    view,
    price: (call) => priceNow(call, day, view),
    verdict: (call) => buyVerdict(call, priceNow(call, day, view), view, stale),
    move: (call) => sinceClose(call, priceNow(call, day, view), view, stale),
    worth: (call) => holdWorthNow(call, priceNow(call, day, view), view, stale),
  }
  const desk = deskOf(day)
  const picks: Pickable[] = [...desk.buys, ...desk.orders, ...desk.paced, ...desk.young, ...desk.holds]
  const [chosen, setChosen] = useState<string | null>(null)
  const [cashText, setCashText] = useState('')
  const cash = parseCash(cashText)
  const allocation = cash === null || stale ? null : allocate(desk.buys, cash)
  const wide = layout === 'wide'
  // The top buy he can place, else a sale he can, before a buy that waits.
  const first = desk.buys.find((b) => b.order !== null) ?? desk.orders[0] ?? picks[0] ?? null
  const selected = picks.find((c) => c.stock.isin === chosen) ?? (wide ? first : null)
  const isin = selected?.stock.isin ?? null

  const close = () => {
    const opener = isin
    setChosen(null)
    if (opener !== null) document.querySelector<HTMLButtonElement>(`[data-isin="${opener}"]`)?.focus()
  }
  const detail = selected && <Detail call={selected} day={day} now={now} closesAt={read.closes_at} stale={stale} allocation={allocation} onClose={wide ? null : close} />
  const picker: Picker = {
    isin,
    inline: !wide,
    choose: (next) => setChosen(!wide && next === isin ? null : next),
    detail,
  }

  const phone = layout === 'phone'
  const since = sinceLine(day.since)
  const unpriced = unpricedLine(day)
  const taken = slotsTakenLine(day)
  const closing = !stale || closedToday(read) ? closingLine(read) : null
  const waitingSales = <SalesWaiting desk={desk} day={day} picker={picker} folded={phone} />
  const hold = <Holds desk={desk} day={day} now={now} picker={picker} folded={phone} />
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

      {day.market !== null && <MarketStrip market={day.market} />}

      <LiveAlertsCard alerts={liveAlerts(watchedNames(day), view)} />

      <dl className={styles.summary}>
        <div>
          <dt>{ordersLabel(day, stale)}</dt>
          <dd className={styles.counts}>{ordersCount(day)}</dd>
        </div>
        <div>
          <dt>{WORDS.slot}</dt>
          <dd className="tabular">{slotLine(day)}</dd>
        </div>
        {taken === null ? (
          <div>
            <dt>{WORDS.freed}</dt>
            <dd className="tabular">{formatRupees(day.freed_cash)}</dd>
            <dd className={styles.note}>{WORDS.freedNote}</dd>
          </div>
        ) : (
          <div>
            <dt>{WORDS.slotsTaken}</dt>
            <dd className="tabular">{taken}</dd>
            <dd className={styles.note}>
              {WORDS.freed} {formatRupees(day.freed_cash)}, {WORDS.freedNote}
            </dd>
          </div>
        )}
        <div>
          <dt>{WORDS.stockValue}</dt>
          <dd className="tabular">{formatRupees(day.stock_value)}</dd>
          {unpriced !== null && <dd className={styles.note}>{unpriced}</dd>}
        </div>
      </dl>

      <div className={wide ? styles.withPanel : undefined}>
        <div className={styles.main}>
          <div className={styles.desk}>
            <Buys desk={desk} day={day} now={now} when={stale ? null : placeBuyWhen(read.closes_at)} picker={picker} shown={SHOWN_BUYS[layout]} cash={stale ? null : { text: cashText, set: setCashText, allocation }} />
            <div className={styles.stack}>
              <Sales desk={desk} day={day} now={now} when={stale ? null : placeWhen(read.closes_at)} stale={stale} picker={picker} />
              {!phone && waitingSales}
            </div>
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

function Sales({ desk, day, now, when, stale, picker }: { desk: Desk; day: TodayDay; now: Now; when: string | null; stale: boolean; picker: Picker }) {
  return (
    <Card title={salesHeading(day, stale)} description={WORDS.marketOrders} className={`${styles.card} ${styles.sells}`}>
      {when !== null && desk.orders.length > 0 && <p className={styles.text}>{when}</p>}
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
                <span>
                  {sharesLine(call)}
                  <TaxNote text={saleTaxShort(call)} />
                </span>{' '}
                <span className={styles.num}>
                  {amountLine(call)} <span className={styles.sub}>{WORDS.atClose}</span>
                </span>{' '}
                <span className={styles[call.progress?.state ?? 'open']}>{STATUS[call.progress?.state ?? 'open']}</span>{' '}
                <PriceNow call={call} now={now} />
              </Row>
            ))}
          </ul>
        </div>
      )}
      <p className={styles.small}>{salesRule(day)}</p>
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

/** The cash he typed and how it splits over the buys; null on an earlier day's calls. */
interface Cash {
  text: string
  set: (text: string) => void
  allocation: Allocation | null
}

function Buys({ desk, day, now, when, picker, shown, cash }: { desk: Desk; day: TodayDay; now: Now; when: string | null; picker: Picker; shown: number; cash: Cash | null }) {
  const [all, setAll] = useState(false)
  const { buys } = desk
  const waiting = buysWaiting(buys, day)
  const rows = all ? buys : buys.slice(0, shown)
  const placed = buys.some((b) => b.order !== null)
  const within = buysNowLine(buys.map((b) => ({ symbol: b.stock.symbol, verdict: now.verdict(b) })))
  return (
    <Card
      title={WORDS.whatToBuy}
      description={WORDS.buysKey}
      actions={waiting !== null && <span className={styles.waitTag}>{waiting}</span>}
      className={`${styles.card} ${styles.buys}`}
    >
      {when !== null && placed && <p className={styles.text}>{when}</p>}
      {within !== null && <p className={styles.within}>{within}</p>}
      {cash !== null && placed && (
        <div className={styles.cash}>
          <label className={styles.cashLabel}>
            {WORDS.cash}
            <Input
              className={styles.cashInput}
              inputMode="decimal"
              autoComplete="off"
              placeholder="0"
              value={cash.text}
              onChange={(event) => cash.set(event.target.value)}
              aria-describedby="cash-note"
            />
          </label>
          <p id="cash-note" className={styles.small} aria-live="polite">
            {cash.allocation === null ? WORDS.cashHint : cashLine(cash.allocation)}
          </p>
        </div>
      )}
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
                  <span className={styles.sub}>
                    {rankLine(call.facts)} · {WORDS.stop} {formatRupees(call.facts.exit_line)} ({exitShort(call)})
                  </span>
                </span>{' '}
                {call.order === null ? (
                  <span className={styles.reason}>{laterReason(call, day)}</span>
                ) : (
                  <>
                    <span className={styles.num}>
                      <span className="tabular">{formatInr(call.order.limit)}</span> <span className={styles.sub}>{WORDS.orLess}</span>
                    </span>{' '}
                    <BuySize call={call} allotted={cash?.allocation?.buys.get(call.stock.isin) ?? null} />
                  </>
                )}{' '}
                <PriceNow call={call} now={now} />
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
      {placed && when !== null && <p className={styles.small}>{LIST_HOLDS}</p>}
    </Card>
  )
}

/** A call's price now, how far it is from the close the call used, when it traded, and for a buy whether it is within the limit. */
function PriceNow({ call, now }: { call: TodaySale | TodayBuy; now: Now }) {
  const shown = now.price(call)
  const verdict = call.verb === 'buy' ? now.verdict(call) : null
  const move = now.move(call)
  return (
    <span className={styles.now}>
      <span className="tabular">{formatInr(shown.price)}</span>
      {shown.kind === 'live' && now.view.open && ` ${WORDS.live}`}
      {move !== null && (
        <>
          {' '}
          <Change kind="inr" value={move.diff} />
          {move.percent !== null && (
            <>
              {' '}
              (<Change kind="percent" value={move.percent} decimals={1} />)
            </>
          )}{' '}
          {sinceCloseWords(call)}
        </>
      )}
      {verdict !== null && (
        <>
          {' '}
          <b className={verdict === 'within' ? styles.canBuy : styles.mustWait}>{VERDICT[verdict]}</b>
        </>
      )}{' '}
      <span className={isStale(shown) ? styles.mustWait : styles.muted}>{priceLabel(shown, now.view)}</span>
    </span>
  )
}

/** A placed buy's size: the rule's, or what his cash buys of it once he types it. */
function BuySize({ call, allotted }: { call: TodayBuy; allotted: Allotted | null }) {
  if (allotted === null) {
    return (
      <span className={styles.num}>
        {amountLine(call)} <span className={styles.sub}>{sharesLine(call)}</span>
      </span>
    )
  }
  return (
    <span className={styles.num}>
      {allottedAmount(allotted)} <span className={styles.sub}>{allottedLine(allotted)}</span>
    </span>
  )
}

/** A row's long-term note, muted on a line of its own; nothing when unknown. */
function TaxNote({ text }: { text: string | null }) {
  if (text === null) return null
  return (
    <>
      {' '}
      <span className={styles.sub}>{text}</span>
    </>
  )
}

function MarketStrip({ market }: { market: TodayMarket }) {
  const breadth = breadthLine(market)
  const vix = vixLine(market)
  return (
    <section className={`${styles.market} ${styles[market.regime]}`} aria-label={WORDS.regime}>
      <p className={styles.regime}>
        <span className={styles.regimeDot} aria-hidden />
        {WORDS.regime}: <b>{REGIME[market.regime]}</b>
      </p>
      <p className={styles.regimeMeaning}>{regimeMeaning(market)}</p>
      <ul className={styles.marketFacts}>
        <li>{niftyLine(market)}</li>
        {breadth !== null && <li>{breadth}</li>}
        {vix !== null && <li>{vix}</li>}
      </ul>
    </section>
  )
}

function Holds({ desk, day, now, picker, folded }: { desk: Desk; day: TodayDay; now: Now; picker: Picker; folded: boolean }) {
  const { holds } = desk
  const others = otherLines(day)
  if (holds.length === 0 && others.length === 0) return null
  const body = (
    <>
      {holds.length > 0 && (
        <ul className={`${styles.list} ${styles.holdRows}`}>
          {holds.map((call) => (
            <Row key={call.stock.isin} call={call} picker={picker} className={styles.holdRow}>
              <span className={styles.symbol}>{call.stock.symbol}</span>{' '}
              <HoldWorth call={call} now={now} />{' '}
              <span className={`${styles.num} tabular`}>
                {WORDS.stop} {formatRupees(call.facts.exit_line)} <span className={styles.sub}>{exitShort(call)}</span>
              </span>{' '}
              <span className={styles.num}>
                <TaxNote text={holdTaxShort(call, day)} />
              </span>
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
      {holds.length > 0 && <span className={`${styles.holdValue} tabular`}>{formatRupees(holdsValue(holds.map((h) => now.worth(h) ?? h.value)))}</span>}
      {body}
    </section>
  )
}

/** A hold's worth: at the price now when there is one, else at the last close. */
function HoldWorth({ call, now }: { call: TodayHold; now: Now }) {
  const worth = now.worth(call)
  return (
    <span className={`${styles.num} tabular`}>
      {formatRupees(worth ?? call.value)}
      {worth !== null && <span className={styles.sub}> {now.view.open && now.price(call).kind === 'live' ? WORDS.live : WORDS.lastTrade}</span>}
    </span>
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
function Detail({ call, day, now, closesAt, stale, allocation, onClose }: { call: Pickable; day: TodayDay; now: Now; closesAt: string | null; stale: boolean; allocation: Allocation | null; onClose: (() => void) | null }) {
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
              {orderLine(call, stale)} · {amountLine(call)}{call.verb === 'buy' ? '' : ` ${WORDS.atClose}`}
            </p>
          )}
          {call.progress?.state === 'done' && <p className={styles.state}>{WORDS.done}</p>}
          {call.progress?.state === 'partly' && <p className={styles.state}>{WORDS.partly}</p>}
          <p className={styles.text}>{rowReason(call, day)}</p>
        </div>
      )}
      {call.verb !== 'sell' && call.verb !== 'trim' && <Levels call={call} day={day} now={now} closesAt={closesAt} stale={stale} allotted={call.verb === 'buy' ? (allocation?.buys.get(call.stock.isin) ?? null) : null} />}
      {(call.verb === 'sell' || call.verb === 'trim') && call.order !== null && call.progress?.state !== 'done' && (
        <div className={styles.part}>
          <h4 className={styles.partTitle}>{WORDS.howToSell}</h4>
          <dl className={styles.levels}>
            <div>
              <dt>{WORDS.sellWhen}</dt>
              <dd>{saleWhen(closesAt, stale)}</dd>
            </div>
            <div>
              <dt>{WORDS.sellPrice}</dt>
              <dd>
                {sellPriceLine(now.price(call), now.view)}
                {now.move(call) !== null && <span className={styles.sub}>{sinceCloseAbout(call)}</span>}
              </dd>
            </div>
          </dl>
        </div>
      )}
      <div className={styles.part}>
        <h4 className={styles.partTitle}>{WORDS.why}</h4>
        <ul className={styles.reasons}>
          {reasons(call, day).map((reason) => (
            <li key={reason.text}>
              <span>
                <Marker mark={reason.mark} /> {reason.text}
              </span>
            </li>
          ))}
        </ul>
      </div>
      {(call.verb === 'sell' || call.verb === 'trim') && <Tax call={call} day={day} />}
    </section>
  )
}

/** When to buy and sell a stock, its entry, size, stop loss, daily range and long-term date. */
function Levels({ call, day, now, closesAt, stale, allotted }: { call: TodayBuy | TodayHold; day: TodayDay; now: Now; closesAt: string | null; stale: boolean; allotted: Allotted | null }) {
  const lines: { label: string; text: string; note?: string }[] = []
  if (call.verb === 'buy') {
    if (call.order !== null && call.progress?.state !== 'done') lines.push({ label: WORDS.buyWhen, text: buyWhen(closesAt, stale) })
    lines.push({ label: WORDS.limit, text: limitLine(call, stale) })
    const shown = now.price(call)
    const verdict = now.verdict(call)
    lines.push({
      label: WORDS.priceNow,
      text: `${formatInr(shown.price)} (${priceLabel(shown, now.view)}).${verdict === null ? '' : ` ${verdictAbout(call, verdict)}`}`,
      note: now.move(call) === null ? undefined : sinceCloseAbout(call),
    })
    const size = sizeLine(call)
    if (size !== null) lines.push({ label: WORDS.amount, text: size })
    if (allotted !== null) lines.push({ label: WORDS.cash, text: `${allottedLine(allotted)}, ${allottedAmount(allotted)}` })
    const loss = stopLossAmount(call, allotted)
    lines.push({ label: WORDS.stop, text: loss === null ? `${buyExitLine(call)}.` : `${buyExitLine(call)}. ${loss}`, note: stopAbout(call.facts) })
  } else {
    lines.push({ label: WORDS.stop, text: `${exitLine(call.facts)}.`, note: stopAbout(call.facts) })
  }
  const sell = sellWhen(day)
  if (sell !== null) lines.push({ label: WORDS.sellWhen, text: sell })
  const atr = atrLine(call.facts)
  const longTerm = call.verb === 'buy' ? buyLongTerm(call, stale) : holdTaxLine(call, day)
  return (
    <div className={styles.part}>
      <h4 className={styles.partTitle}>{WORDS.levels}</h4>
      <dl className={styles.levels}>
        {lines.map((line) => (
          <div key={line.label}>
            <dt>{line.label}</dt>
            <dd>
              {line.text}
              {line.note !== undefined && <span className={styles.sub}>{line.note}</span>}
            </dd>
          </div>
        ))}
        {atr !== null && (
          <div>
            <dt>{WORDS.range}</dt>
            <dd>{atr}</dd>
          </div>
        )}
        {longTerm !== null && (
          <div>
            <dt>{WORDS.longTerm}</dt>
            <dd>{longTerm}</dd>
          </div>
        )}
      </dl>
    </div>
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

function Tax({ call, day }: { call: TodaySale; day: TodayDay }) {
  const lead = taxLead(call)
  const short = saleShortLine(call, day)
  const waits = short === null ? waitLines(call) : [short, ...waitLines(call)]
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
