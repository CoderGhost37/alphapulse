import { Lock } from 'lucide-react'
import { useAuthState, useLockPortfolio, usePortfolioAccess } from '../api/auth'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { formatIstDateTime } from '../lib/format'
import { AccessUnread, UnlockForm } from '../shell/PortfolioGate'
import styles from './SystemCards.module.css'

const COVERS = 'Today, Portfolio, Alerts and Rules, and the parts of other screens that show your holdings'

/** Whether a portfolio lock is set and whether this browser has it unlocked, with the way to change either. */
export function PortfolioLockCard() {
  const access = usePortfolioAccess()
  const auth = useAuthState()
  const lock = useLockPortfolio()
  return (
    <Card
      title="Portfolio lock"
      description={`A second password on ${COVERS}. With it you can share the login password without sharing your portfolio.`}
    >
      {access === 'unknown' && <LoadingSkeleton shapes={['form']}>Checking portfolio access.</LoadingSkeleton>}
      {access === 'unread' && <AccessUnread />}
      {access === 'open' && (
        <p className={styles.note}>
          No portfolio lock is set, so anyone who logs in sees your portfolio. To set one, run{' '}
          <code>uv run alphapulse auth set-portfolio-lock</code> in <code>backend/</code> on the server.
        </p>
      )}
      {access === 'locked' && (
        <>
          <p className={styles.note}>The portfolio is locked on this browser. Unlocking lasts 12 hours.</p>
          <UnlockForm />
        </>
      )}
      {access === 'unlocked' && (
        <>
          <p className={styles.note}>
            Unlocked on this browser until {formatIstDateTime(auth.data?.unlocked_until)}. Logging out locks it too.
          </p>
          <div>
            <Button disabled={lock.isPending} onClick={() => lock.mutate()}>
              <Lock size={16} aria-hidden />
              {lock.isPending ? 'Locking' : 'Lock portfolio'}
            </Button>
          </div>
          {lock.isError && (
            <p className={styles.alert} role="alert">
              Not locked: {lock.error.message}
            </p>
          )}
        </>
      )}
    </Card>
  )
}
