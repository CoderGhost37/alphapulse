import { Calculator } from 'lucide-react'
import { useState } from 'react'
import { formatAsOf } from '../lib/format'
import { Button } from './Button'
import styles from './CalculationDrawer.module.css'
import { Sheet } from './Sheet'
import { StatusBadge } from './StatusBadge'

export interface CalculationInput {
  name: string
  /** Already formatted for display. Money goes through lib/format first. */
  value: string
  /** Where the value came from, for example "Upstox, quote" or "AMFI NAV file". */
  source: string
  /** ISO timestamp or market date of the data. Shown in IST. */
  asOf: string
  stale?: boolean
}

export interface CalculationStep {
  description: string
  /** The expression with real numbers substituted. */
  expression?: string
  result: string
}

/** A rule or document the figure rests on, such as a tax rule's official source. */
export interface CalculationReference {
  label: string
  href: string
  /** The passage relied on, or how it was checked. */
  detail?: string
}

/** The "nothing hidden" contract for any computed figure (plan, Nothing hidden). */
export interface Calculation {
  title: string
  result: { label: string; value: string }
  formula: string
  inputs: readonly CalculationInput[]
  steps: readonly CalculationStep[]
  references?: readonly CalculationReference[]
}

interface CalculationDrawerProps {
  calculation: Calculation
  open: boolean
  onClose: () => void
}

export function CalculationDrawer({ calculation, open, onClose }: CalculationDrawerProps) {
  return (
    <Sheet open={open} onClose={onClose} title="How was this calculated">
      <div className={styles.content}>
        <div>
          <p className={styles.eyebrow}>{calculation.title}</p>
          <p className={styles.resultLabel}>{calculation.result.label}</p>
          <p className={`${styles.result} tabular`}>{calculation.result.value}</p>
        </div>

        <section aria-labelledby="calc-formula">
          <h3 id="calc-formula" className={styles.heading}>
            Formula
          </h3>
          <code className={`${styles.formula} tabular`}>{calculation.formula}</code>
        </section>

        <section aria-labelledby="calc-inputs">
          <h3 id="calc-inputs" className={styles.heading}>
            Inputs
          </h3>
          <ul className={styles.inputs}>
            {calculation.inputs.map((input) => (
              <li key={input.name} className={styles.input}>
                <div className={styles.inputRow}>
                  <span>{input.name}</span>
                  <span className="tabular">{input.value}</span>
                </div>
                <p className={styles.provenance}>
                  {input.source}, as of {formatAsOf(input.asOf)}
                  {input.stale && (
                    <>
                      {' '}
                      <StatusBadge status="stale" />
                    </>
                  )}
                </p>
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="calc-steps">
          <h3 id="calc-steps" className={styles.heading}>
            Steps
          </h3>
          <ol className={styles.steps}>
            {calculation.steps.map((step) => (
              <li key={step.description} className={styles.step}>
                <p>{step.description}</p>
                {step.expression && (
                  <code className={`${styles.expression} tabular`}>{step.expression}</code>
                )}
                <p className={`${styles.stepResult} tabular`}>{step.result}</p>
              </li>
            ))}
          </ol>
        </section>

        {calculation.references && calculation.references.length > 0 && (
          <section aria-labelledby="calc-sources">
            <h3 id="calc-sources" className={styles.heading}>
              Sources
            </h3>
            <ul className={styles.inputs}>
              {calculation.references.map((reference, index) => (
                <li key={`${reference.href}-${index}`} className={styles.input}>
                  <a href={reference.href} target="_blank" rel="noreferrer" className={styles.link}>
                    {reference.label}
                  </a>
                  {reference.detail && <p className={styles.provenance}>{reference.detail}</p>}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </Sheet>
  )
}

/** A quiet trigger that owns the drawer's open state. */
export function HowCalculated({ calculation }: { calculation: Calculation }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button variant="ghost" onClick={() => setOpen(true)}>
        <Calculator size={14} aria-hidden />
        How was this calculated
      </Button>
      <CalculationDrawer calculation={calculation} open={open} onClose={() => setOpen(false)} />
    </>
  )
}
