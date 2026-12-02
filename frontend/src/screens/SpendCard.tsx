import Big from 'big.js'
import { useId, useState, type FormEvent } from 'react'
import { useSetCap, useSpend } from '../api/extraction'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { formatIstDate, formatUsd } from '../lib/format'
import styles from './SpendCard.module.css'

const CAP = /^\d{1,4}(\.\d{1,2})?$/
const MAX_CAP = new Big('1000')

function validCap(value: string): boolean {
  return CAP.test(value) && new Big(value).lte(MAX_CAP)
}

/** This IST month's OpenAI spend against the cap, and the cap itself. */
export function SpendCard() {
  const spend = useSpend()
  const setCap = useSetCap()
  const [draft, setDraft] = useState('')
  const id = useId()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (validCap(draft)) setCap.mutate(draft, { onSuccess: () => setDraft('') })
  }

  return (
    <Card
      title="OpenAI spend"
      description="Document extraction only. Costs are from each answer's token usage at published rates plus 10%, never below the bill. A sent request with no usage counts at its full reservation."
    >
      {spend.isPending && <LoadingSkeleton shapes={['form']}>Loading the spend.</LoadingSkeleton>}
      {spend.isError && (
        <p role="alert" className={styles.error}>
          {spend.error.message}
        </p>
      )}
      {spend.data && (
        <dl className={styles.figures} aria-label="OpenAI spend this month">
          <div>
            <dt>Month from</dt>
            <dd>{formatIstDate(spend.data.month)}</dd>
          </div>
          <div>
            <dt>Spent</dt>
            <dd className="tabular">{formatUsd(spend.data.spent_usd)}</dd>
          </div>
          <div>
            <dt>Cap</dt>
            <dd className="tabular">{formatUsd(spend.data.cap_usd)}</dd>
          </div>
          <div>
            <dt>Left</dt>
            <dd className="tabular">{formatUsd(spend.data.remaining_usd)}</dd>
          </div>
        </dl>
      )}
      <form className={styles.form} onSubmit={submit} aria-label="Change the monthly cap">
        <div className={styles.field}>
          <label htmlFor={id}>New monthly cap (US$)</label>
          <Input
            id={id}
            inputMode="decimal"
            value={draft}
            aria-describedby={`${id}-hint`}
            onChange={(event) => setDraft(event.target.value.trim())}
          />
          <span id={`${id}-hint`} className={styles.hint}>
            Up to US$1,000. A request is sent only if its most possible cost fits in what is left this month.
          </span>
        </div>
        <Button type="submit" disabled={!validCap(draft) || setCap.isPending}>
          {setCap.isPending ? 'Saving…' : 'Save cap'}
        </Button>
      </form>
      {setCap.isError && (
        <p role="alert" className={styles.error}>
          {setCap.error.message}
        </p>
      )}
    </Card>
  )
}
