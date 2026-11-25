import Big from 'big.js'
import type { CSSProperties } from 'react'
import type { PickAction, PicksMonth } from '../api/picks'
import { Change } from '../components/Change'
import { formatInr, formatIstDayMonth, formatMonthName, formatShare } from '../lib/format'
import styles from './PickDetail.module.css'
import {
  ACTION_TAG,
  NO_PLAN_MONEY,
  cashAfterLine,
  chargesLine,
  driftLine,
  gainLine,
  growwDetail,
  longTermLine,
  planPriceLine,
  pricesNote,
  sectorSentence,
  shareBar,
  shareBarTitle,
  skipSentence,
  stepSentence,
  whyLines,
} from './pickSentences'

/** Everything behind one step: what to do, why, its money and tax, what Groww shows, the sector, news and prices. */
export function PickDetail({ action, month, size, withCash = false }: { action: PickAction; month: PicksMonth; size: number; withCash?: boolean }) {
  const name = formatMonthName(month.month, { year: false })
  const price = action.price
  const planPrice = planPriceLine(action.step)
  const drift = driftLine(action)
  const skip = skipSentence(action)
  const groww = growwDetail(action.step)
  const bar = shareBar(action)
  return (
    <div className={styles.detail}>
      <div className={styles.lead}>
        <span className={styles.tag}>{ACTION_TAG[action.action]}</span>
        <h3 className={styles.title}>{action.name}</h3>
        <p className={styles.step}>{stepSentence(action)}</p>
        {planPrice && <p className={styles.note}>{planPrice}</p>}
        {drift && <p className={styles.note}>{drift}</p>}
        {skip && <p className={styles.note}>{skip}</p>}
      </div>
      <div className={styles.columns}>
        <div className={styles.column}>
        {bar && <ShareBar title={shareBarTitle(action, withCash)} held={bar.held} target={bar.target} planned={action.step !== null} />}
        <section className={styles.block} aria-label="Why">
          <h4>Why</h4>
          <ul className={styles.why}>
            {whyLines(action, month, size, withCash).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
        <StepMoney action={action} />
        {groww.length > 0 && (
          <section className={styles.block} aria-label="What Groww shows">
            <h4>What Groww shows</h4>
            {groww.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </section>
        )}
        </div>
        <div className={`${styles.column} ${styles.more}`}>
          {action.sector && (
            <section aria-label="Sector">
              <h4>{action.sector.name} sector</h4>
              <p>{sectorSentence(action.sector)}</p>
            </section>
          )}
          <section aria-label="Recent news">
            <h4>Recent news</h4>
            {action.news.length === 0 ? (
              <p>No news for this stock in the last two weeks.</p>
            ) : (
              <ul className={styles.news}>
                {action.news.map((item) => (
                  <li key={item.link}>
                    <time dateTime={item.published_at}>{formatIstDayMonth(item.published_at)}</time>
                    <a href={item.link} target="_blank" rel="noreferrer">
                      {item.heading}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section aria-label="Prices behind this suggestion">
            <h4>Prices behind this suggestion</h4>
            {price === null ? (
              <p>No price on file yet.</p>
            ) : (
              <dl className={styles.prices}>
                <div>
                  <dt>Last close</dt>
                  <dd>{formatInr(price.close)}</dd>
                </div>
                <div>
                  <dt>{name} low</dt>
                  <dd>{formatInr(price.month_low)}</dd>
                </div>
                <div>
                  <dt>{name} high</dt>
                  <dd>{formatInr(price.month_high)}</dd>
                </div>
              </dl>
            )}
            <p>{pricesNote(action, month)}</p>
          </section>
        </div>
      </div>
    </div>
  )
}

/** His share against the target share, on one scale (mockup B). */
function ShareBar({ title, held, target, planned }: { title: string; held: string; target: string; planned: boolean }) {
  const have = new Big(held)
  const want = new Big(target)
  const top = (have.gt(want) ? have : want).times('1.1')
  const at = (value: Big) => (top.eq(0) ? '0%' : `${value.div(top).times(100).toFixed(2)}%`)
  const style = { '--held': at(have), '--target': at(want) } as CSSProperties
  return (
    <section className={styles.block} aria-label="Your share and the target">
      <h4>{title}</h4>
      <div className={styles.bar} style={style} aria-hidden>
        <i className={styles.held} />
        <i className={styles.mark} />
      </div>
      <p className={styles.barLabels}>
        <span>
          {planned ? 'You held' : 'You hold'} {formatShare(held)}
        </span>
        <span>Target {formatShare(target)}</span>
      </p>
    </section>
  )
}

/** A sale's gain, charges and tax timing, or a buy's charges and the cash left, from the plan. */
function StepMoney({ action }: { action: PickAction }) {
  const step = action.step
  if (step === null) {
    return action.action === 'hold' || action.action === 'keep' ? null : (
      <section className={styles.block} aria-label="Money">
        <h4>Money</h4>
        <p>{NO_PLAN_MONEY}</p>
      </section>
    )
  }
  const charges = chargesLine(step)
  switch (action.action) {
    case 'sell':
    case 'trim': {
      const gain = gainLine(step)
      const later = longTermLine(step)
      return (
        <section className={styles.block} aria-label="Gain and tax">
          <h4>Gain and tax</h4>
          {gain.kind === 'parts' ? (
            <ul className={styles.gains}>
              {gain.parts.map((part) => (
                <li key={part.label}>
                  {part.label} <Change kind="inr" value={part.value} />
                </li>
              ))}
            </ul>
          ) : (
            <p>{gain.text}.</p>
          )}
          {step.tax_refused && <p>{step.tax_refused}</p>}
          {charges && <p>{charges}, an estimate.</p>}
          {later && <p>{later}</p>}
        </section>
      )
    }
    case 'buy':
    case 'add': {
      const after = cashAfterLine(step)
      return charges || after ? (
        <section className={styles.block} aria-label="Money">
          <h4>Money</h4>
          {charges && <p>{charges}, an estimate.</p>}
          {after && <p>{after.text}, at the plan’s prices.</p>}
        </section>
      ) : null
    }
    case 'hold':
    case 'keep':
      return null
  }
}
