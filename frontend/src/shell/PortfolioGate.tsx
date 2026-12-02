import { LockOpen } from 'lucide-react'
import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { showsPortfolio, usePortfolioAccess, useUnlockPortfolio } from '../api/auth'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Input } from '../components/ui/input'
import styles from './PortfolioGate.module.css'

/**
 * A screen that shows the portfolio. While the portfolio is locked to this browser it shows the
 * unlock card instead, so the screen never mounts and asks the api for nothing.
 */
export function PortfolioGate({ label, children }: { label: string; children: ReactNode }) {
  const access = usePortfolioAccess()
  if (access === 'unknown') {
    return (
      <Page>
        <PageHeader title={label} />
        <LoadingSkeleton shapes={['form']}>Checking portfolio access.</LoadingSkeleton>
      </Page>
    )
  }
  if (showsPortfolio(access)) return children
  return (
    <Page>
      <PageHeader title={label} />
      <Card title="Portfolio locked">
        <p className={styles.note}>
          This screen shows your portfolio. Enter the portfolio password to open it on this browser for 12 hours.
        </p>
        <UnlockForm />
      </Card>
    </Page>
  )
}

/** A part of an open screen that reads the portfolio. While the portfolio is locked it shows `fallback`, or nothing. */
export function PortfolioOnly({ children, fallback = null }: { children: ReactNode; fallback?: ReactNode }) {
  return showsPortfolio(usePortfolioAccess()) ? children : fallback
}

export function UnlockForm() {
  const unlock = useUnlockPortfolio()
  const [password, setPassword] = useState('')
  const fieldId = useId()
  const problemId = useId()

  function submit(event: FormEvent) {
    event.preventDefault()
    unlock.mutate(password, { onSuccess: () => setPassword('') })
  }

  return (
    <form className={styles.form} onSubmit={submit} noValidate>
      <label className={styles.field} htmlFor={fieldId}>
        Portfolio password
      </label>
      <div className={styles.row}>
        <Input
          id={fieldId}
          className={styles.input}
          type="password"
          name="portfolio-password"
          autoComplete="off"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={unlock.isError ? true : undefined}
          aria-describedby={unlock.isError ? problemId : undefined}
        />
        <Button type="submit" variant="primary" disabled={unlock.isPending || password === ''}>
          <LockOpen size={16} aria-hidden />
          {unlock.isPending ? 'Unlocking' : 'Unlock'}
        </Button>
      </div>
      {unlock.isPending && <LoadingSkeleton shapes={['form']}>Unlocking the portfolio.</LoadingSkeleton>}
      {unlock.isError && (
        <p id={problemId} className={styles.problem} role="alert">
          {unlock.error.message}
        </p>
      )}
    </form>
  )
}
