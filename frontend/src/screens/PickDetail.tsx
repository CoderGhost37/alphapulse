import type { PickAction, PicksMonth, PicksPortfolio } from '../api/picks'
import { formatInr, formatIstDayMonth, formatMonthName } from '../lib/format'
import styles from './PickDetail.module.css'
import { ACTION_TAG, orderLine, priceSentence, pricesNote, sectorSentence, whySentence } from './pickSentences'

/** Everything behind one suggestion: what to do, why, its sector, recent news and the prices used. */
export function PickDetail({ action, month, portfolio }: { action: PickAction; month: PicksMonth; portfolio: PicksPortfolio }) {
  const order = orderLine(action, portfolio)
  const name = formatMonthName(month.month, { year: false })
  const price = action.price
  return (
    <div className={styles.detail}>
      <div className={styles.lead}>
        <span className={styles.tag}>{ACTION_TAG[action.action]}</span>
        <h3 className={styles.title}>{action.name}</h3>
        <p className={styles.size}>
          <strong>{order.lead}</strong> · {order.note}
        </p>
        <p className={styles.price}>{priceSentence(action)}</p>
      </div>
      <section className={styles.why} aria-label="Why">
        <h4>Why</h4>
        <p>{whySentence(action, month)}</p>
      </section>
      <div className={styles.more}>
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
  )
}
