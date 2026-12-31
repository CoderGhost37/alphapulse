import { Card } from '../components/Card'
import { Change } from '../components/Change'
import type { LiveAlert } from '../lib/liveAlerts'
import styles from './LiveAlertsCard.module.css'
import { ALERTS_ABOUT, ALERT_WORDS, WORDS, alertPrice } from './todaySentences'

/** The big falls and circuit limits among his holdings and Today's calls, and nothing while there are none. */
export function LiveAlertsCard({ alerts }: { alerts: readonly LiveAlert[] }) {
  if (alerts.length === 0) return null
  return (
    <Card title={WORDS.alerts} description={ALERTS_ABOUT}>
      <ul className={styles.list}>
        {alerts.map((alert) => (
          <li key={alert.isin}>
            <b>{alert.symbol}</b>{' '}
            {alert.fall !== null && (
              <>
                <Change kind="percent" value={alert.fall} decimals={1} /> {ALERT_WORDS.fell}
                {alert.circuit === null ? '' : ','}{' '}
              </>
            )}
            {alert.circuit !== null && <>{ALERT_WORDS[alert.circuit]} </>}
            <span className={styles.price}>{alertPrice(alert)}</span>
          </li>
        ))}
      </ul>
    </Card>
  )
}
