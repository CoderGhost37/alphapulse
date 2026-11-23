import { useId, useState } from 'react'
import { useShownPrice } from '../api/live'
import {
  indexClose,
  PARTICIPANT_LABELS,
  useMarketFlows,
  useMarketStrip,
  type StripFlow,
  type StripIndex,
} from '../api/market'
import { SOURCE_LABELS } from '../api/macro'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { formatCrore, formatIstDate, formatPercent, formatQuantity } from '../lib/format'
import { isStale, oneDay, shownLabel, type Shown } from '../lib/shownPrice'
import { FlowsChart } from './FlowsChart'
import styles from './MarketStrip.module.css'

type PriceChange = Pick<NonNullable<StripIndex['change_1d']>, 'percent' | 'reason'>

function level(value: string | null): string {
  return formatQuantity(value, { decimals: 2 })
}

function ChangeCell({ label, change }: { label: string; change: PriceChange | null }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {change?.percent != null ? (
          <Change kind="percent" value={change.percent} />
        ) : (
          <span className={styles.none} title={change?.reason ?? undefined}>
            –<span className="sr-only">{change?.reason ?? 'Not available'}</span>
          </span>
        )}
      </dd>
    </div>
  )
}

function AsOf({ shown, source }: { shown: Shown; source: StripIndex['source'] }) {
  return (
    <p className={isStale(shown) ? styles.stale : styles.asOf}>
      {shownLabel(shown)} · {SOURCE_LABELS[source]}
    </p>
  )
}

/** Under a live level, says which figures are still the stored close's. */
function StoredFor({ shown, day, what }: { shown: Shown; day: string | null; what: string }) {
  if (shown.kind === 'close' || day === null) return null
  return (
    <p className={styles.asOf}>
      {what} from the close of {formatIstDate(day)}
    </p>
  )
}

function IndexTile({ index }: { index: StripIndex }) {
  const shown = useShownPrice(`index:${index.code}`, indexClose(index))
  return (
    <li className={styles.tile}>
      <h3 className={styles.tileName}>{index.name}</h3>
      {shown === null ? (
        <p className={styles.missing}>{index.missing}</p>
      ) : (
        <>
          <p className={`${styles.level} tabular`}>{level(shown.price)}</p>
          <dl className={styles.changes}>
            <ChangeCell label="1 day" change={oneDay(shown, index.change_1d)} />
            <ChangeCell label="1 month" change={index.change_1m} />
            <ChangeCell label="1 year" change={index.change_1y} />
          </dl>
          <AsOf shown={shown} source={index.source} />
          <StoredFor shown={shown} day={index.day} what="1 month and 1 year" />
          {index.stale && <p className={styles.stale}>{index.stale}</p>}
        </>
      )}
    </li>
  )
}

function VixTile({ vix }: { vix: StripIndex }) {
  const shown = useShownPrice(`index:${vix.code}`, indexClose(vix))
  const range = vix.range_1y
  return (
    <li className={styles.tile}>
      <h3 className={styles.tileName}>{vix.name}</h3>
      {shown === null ? (
        <p className={styles.missing}>{vix.missing}</p>
      ) : (
        <>
          <p className={`${styles.level} tabular`}>{level(shown.price)}</p>
          <dl className={styles.changes}>
            <ChangeCell label="1 day" change={oneDay(shown, vix.change_1d)} />
          </dl>
          {range && (
            <div className={styles.range}>
              <p className={styles.rangeText}>
                1-year range <span className="tabular">{level(range.low)}</span> to{' '}
                <span className="tabular">{level(range.high)}</span>
                {range.partial ? ' (history shorter than a year)' : ''}
              </p>
              {vix.range_position !== null && (
                <>
                  <div className={styles.track} aria-hidden>
                    <span className={styles.marker} style={{ left: `${Math.min(100, Math.max(0, Number(vix.range_position)))}%` }} />
                  </div>
                  <p className={styles.rangeText}>{formatPercent(vix.range_position, { decimals: 0 })} of the way from the low to the high</p>
                </>
              )}
            </div>
          )}
          <AsOf shown={shown} source={vix.source} />
          <StoredFor shown={shown} day={vix.day} what="The 1-year range and position" />
          {vix.stale && <p className={styles.stale}>{vix.stale}</p>}
        </>
      )}
    </li>
  )
}

function FlowTile({ flow }: { flow: StripFlow }) {
  const name = `${PARTICIPANT_LABELS[flow.participant]} net, cash market`
  return (
    <li className={styles.tile}>
      <h3 className={styles.tileName}>{name}</h3>
      {flow.latest === null || flow.day === null ? (
        <p className={styles.missing}>{flow.missing}</p>
      ) : (
        <>
          <p className={styles.level}>
            <Change kind="crore" value={flow.latest.net} />
          </p>
          <dl className={`${styles.changes} ${styles.amounts}`}>
            <div>
              <dt>Bought</dt>
              <dd className="tabular">{formatCrore(flow.latest.buy)}</dd>
            </div>
            <div>
              <dt>Sold</dt>
              <dd className="tabular">{formatCrore(flow.latest.sell)}</dd>
            </div>
            <div>
              <dt>20-session sum</dt>
              <dd>{flow.sum_20 === null ? <span className={styles.none}>–</span> : <Change kind="crore" value={flow.sum_20} />}</dd>
            </div>
          </dl>
          <p className={styles.asOf}>
            Session of {formatIstDate(flow.day)}
            {flow.sum_from ? `, sum from ${formatIstDate(flow.sum_from)}` : ''} · {SOURCE_LABELS[flow.source]}
          </p>
          {flow.missing && <p className={styles.stale}>{flow.missing}</p>}
        </>
      )}
    </li>
  )
}

export function MarketStripCard() {
  const strip = useMarketStrip()
  return (
    <Card
      title="Market strip"
      description="Index levels live from the Upstox feed in market hours and the latest close from Upstox's daily bars otherwise, and FIIs' and DIIs' latest buying and selling in the NSE cash market."
    >
      {strip.isPending && <p role="status">Loading the market strip.</p>}
      {strip.isError && <p role="alert">{strip.error.message}</p>}
      {strip.data && (
        <>
          <ul className={styles.tiles} aria-label="Indices">
            {strip.data.indices.map((index) => (
              <IndexTile key={index.code} index={index} />
            ))}
            <VixTile vix={strip.data.vix} />
          </ul>
          <ul className={styles.tiles} aria-label="FII and DII flows">
            {strip.data.flows.map((flow) => (
              <FlowTile key={flow.participant} flow={flow} />
            ))}
          </ul>
          <section className={styles.notBuilt} aria-label="Not built yet">
            <h3 className={styles.tileName}>Not built yet</h3>
            <ul>
              {strip.data.not_built.map((item) => (
                <li key={item.name}>
                  <strong>{item.name}:</strong> {item.reason}
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </Card>
  )
}

const WINDOWS = [
  { sessions: 60, label: '60 sessions' },
  { sessions: 120, label: '120 sessions' },
  { sessions: 250, label: '250 sessions' },
] as const

export function FlowsCard() {
  const [sessions, setSessions] = useState<number>(60)
  const flows = useMarketFlows(sessions)
  const windowId = useId()
  return (
    <Card
      title="FII and DII flows"
      description="Net buying in the NSE cash market each session, in rupees crore, with each one's 20-session sum. From Upstox, whose history starts on 1 Apr 2026; revised figures replace the first ones."
      actions={
        <label className={styles.field} htmlFor={windowId}>
          <span>Window</span>
          <select id={windowId} value={sessions} onChange={(event) => setSessions(Number(event.target.value))}>
            {WINDOWS.map((option) => (
              <option key={option.sessions} value={option.sessions}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      }
    >
      {flows.isPending && <p role="status">Loading the flows.</p>}
      {flows.isError && <p role="alert">{flows.error.message}</p>}
      {flows.data && <FlowsChart days={flows.data.days} />}
    </Card>
  )
}
