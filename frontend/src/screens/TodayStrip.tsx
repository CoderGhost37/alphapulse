import { Link } from 'react-router'
import { useShownPrice } from '../api/live'
import { indexClose, PARTICIPANT_LABELS, useMarketStrip, type StripFlow, type StripIndex } from '../api/market'
import { SOURCE_LABELS } from '../api/macro'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { formatIstDate, formatQuantity } from '../lib/format'
import { isStale, oneDay, shownLabel } from '../lib/shownPrice'
import { TodayValuationTile } from './NiftyValuation'
import styles from './TodayScreen.module.css'

// The plan's Today strip: Nifty, Sensex, VIX, the last FII and DII print and Nifty P/E against its
// own history. The Market screen has the rest of the indices.
const SHOWN = ['NIFTY 50', 'SENSEX'] as const

function IndexTile({ index }: { index: StripIndex }) {
  const shown = useShownPrice(`index:${index.code}`, indexClose(index))
  const change = shown && oneDay(shown, index.change_1d)
  return (
    <li className={styles.stripTile}>
      <h3 className={styles.stripName}>{index.name}</h3>
      {shown === null ? (
        <p className={styles.stripMissing}>{index.missing}</p>
      ) : (
        <>
          <p className={`${styles.stripLevel} tabular`}>{formatQuantity(shown.price, { decimals: 2 })}</p>
          <p className={styles.stripChange}>
            {change?.percent != null ? (
              <Change kind="percent" value={change.percent} />
            ) : (
              <span className={styles.muted}>{change?.reason ?? 'No 1-day change'}</span>
            )}
          </p>
          <p className={isStale(shown) ? styles.stripStale : styles.stripAsOf}>
            {shownLabel(shown)} · {SOURCE_LABELS[index.source]}
          </p>
          {index.stale && <p className={styles.stripStale}>{index.stale}</p>}
        </>
      )}
    </li>
  )
}

function FlowTile({ flow }: { flow: StripFlow }) {
  return (
    <li className={styles.stripTile} data-kind="flow">
      <h3 className={styles.stripName}>{PARTICIPANT_LABELS[flow.participant]} net, cash</h3>
      {flow.latest === null || flow.day === null ? (
        <p className={styles.stripMissing}>{flow.missing}</p>
      ) : (
        <>
          <p className={styles.stripLevel}>
            <Change kind="crore" value={flow.latest.net} />
          </p>
          <p className={styles.stripAsOf}>
            Session of {formatIstDate(flow.day)} · {SOURCE_LABELS[flow.source]}
          </p>
        </>
      )}
    </li>
  )
}

export function TodayStrip() {
  const strip = useMarketStrip()
  const indices = strip.data
    ? SHOWN.map((code) => strip.data.indices.find((index) => index.code === code)).filter(
        (index): index is StripIndex => index !== undefined,
      )
    : []
  return (
    <Card
      title="Market"
      description="Index levels live in market hours and the latest close otherwise, the latest FII and DII net buying in the NSE cash market, in rupees crore, and Nifty 50 P/E against its own history."
      actions={
        <Link className={styles.link} to="/market">
          Full strip on Market
        </Link>
      }
    >
      {strip.isPending && <p role="status">Loading the market strip.</p>}
      {strip.isError && <p role="alert">{strip.error.message}</p>}
      {strip.data && (
        <>
          <ul className={styles.strip} aria-label="Market strip">
            {indices.map((index) => (
              <IndexTile key={index.code} index={index} />
            ))}
            <IndexTile index={strip.data.vix} />
            {strip.data.flows.map((flow) => (
              <FlowTile key={flow.participant} flow={flow} />
            ))}
            <TodayValuationTile tileClass={styles.stripTile} />
          </ul>
          {strip.data.not_built.length > 0 && (
            <ul className={styles.notBuilt} aria-label="Not built yet">
              {strip.data.not_built.map((item) => (
                <li key={item.name}>
                  <strong>{item.name}, not built:</strong> {item.reason}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  )
}
