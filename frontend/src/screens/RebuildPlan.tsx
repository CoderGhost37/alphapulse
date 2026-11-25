import { useId, useState, type FormEvent } from 'react'
import { CashRefusedError, PlanRebuildRefusedError, useRebuildPlan, type PickAction, type PicksPlan, type PicksPortfolio } from '../api/picks'
import { Button } from '../components/Button'
import { Modal } from '../components/Modal'
import { Input } from '../components/ui/input'
import styles from './RebuildPlan.module.css'
import {
  BUILD_BUTTON,
  CASH_HINT,
  CASH_LABEL,
  CASH_REFUSED,
  CHANGE_AMOUNT_BUTTON,
  EARLIER_SALES_REBUILD,
  REBUILD_BUTTON,
  USE_AMOUNT_BUTTON,
  extraZeroCheck,
  growwSharesLine,
  isDone,
  readCash,
  rebuildLine,
  rebuildRefusedNote,
  sendRebuildButton,
} from './pickSentences'

interface RebuildPlanProps {
  plan: PicksPlan | null
  portfolio: PicksPortfolio
  actions: readonly PickAction[]
  open: boolean
  onClose: () => void
}

/** Asks for the money waiting in Groww and builds the plan again from it and today's holdings. */
export function RebuildPlanDialog({ plan, portfolio, actions, open, onClose }: RebuildPlanProps) {
  return (
    <Modal open={open} onClose={onClose} title={plan ? REBUILD_BUTTON : BUILD_BUTTON}>
      {open && <RebuildForm plan={plan} portfolio={portfolio} actions={actions} onDone={onClose} />}
    </Modal>
  )
}

function RebuildForm({ plan, portfolio, actions, onDone }: Omit<RebuildPlanProps, 'open' | 'onClose'> & { onDone: () => void }) {
  const rebuild = useRebuildPlan()
  const [text, setText] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [checking, setChecking] = useState<{ cash: string; note: string } | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const fieldId = useId()
  const hintId = useId()
  const problemId = useId()
  const soldAlready = plan !== null && actions.some((action) => (action.action === 'sell' || action.action === 'trim') && isDone(action.step))

  function send(cash: string) {
    setRefusal(null)
    rebuild.mutate(
      { cash, planId: plan?.id ?? null },
      {
        onSuccess: onDone,
        onError: (error) => {
          setChecking(null)
          if (error instanceof CashRefusedError) setProblem(CASH_REFUSED)
          else if (error instanceof PlanRebuildRefusedError) setRefusal(rebuildRefusedNote(error.refusal))
          else setRefusal(error.message)
        },
      },
    )
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const read = readCash(text)
    if ('problem' in read) {
      setProblem(read.problem)
      return
    }
    setProblem(null)
    const note = extraZeroCheck(read.cash, portfolio.stock_value)
    if (note !== null) setChecking({ cash: read.cash, note })
    else send(read.cash)
  }

  return (
    <div className={styles.body}>
      {checking === null ? (
        <form className={styles.form} onSubmit={submit} noValidate>
          <label htmlFor={fieldId} className={styles.label}>
            {CASH_LABEL}
          </label>
          <Input
            id={fieldId}
            inputMode="decimal"
            autoComplete="off"
            required
            className={styles.amount}
            value={text}
            onChange={(event) => setText(event.target.value)}
            aria-invalid={problem !== null}
            aria-describedby={problem === null ? hintId : `${problemId} ${hintId}`}
          />
          {problem && (
            <p id={problemId} className={styles.problem}>
              {problem}
            </p>
          )}
          <p id={hintId} className={styles.hint}>
            {CASH_HINT}
          </p>
          <p>{growwSharesLine(plan ? plan.groww_synced_at : portfolio.holdings_as_of)}</p>
          <p>{rebuildLine(plan !== null)}</p>
          {soldAlready && <p>{EARLIER_SALES_REBUILD}</p>}
          <div className={styles.actions}>
            <Button type="submit" variant="primary" disabled={rebuild.isPending}>
              {sendRebuildButton(plan !== null)}
            </Button>
          </div>
        </form>
      ) : (
        <div className={styles.form}>
          <p role="alert" className={styles.check}>
            {checking.note}
          </p>
          <div className={styles.actions}>
            <Button variant="primary" disabled={rebuild.isPending} onClick={() => send(checking.cash)}>
              {USE_AMOUNT_BUTTON}
            </Button>
            <Button disabled={rebuild.isPending} onClick={() => setChecking(null)}>
              {CHANGE_AMOUNT_BUTTON}
            </Button>
          </div>
        </div>
      )}
      {refusal && (
        <p role="alert" className={styles.refusal}>
          {refusal}
        </p>
      )}
    </div>
  )
}
