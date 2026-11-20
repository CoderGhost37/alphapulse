import { formatInr, formatPercent, formatPoints, formatZ, signOfDecimal } from '../lib/format'
import styles from './Change.module.css'

interface ChangeProps {
  kind: 'inr' | 'percent' | 'points' | 'z'
  /** A decimal string from the API. Percent values and percentage points are in percent units. */
  value: string
}

const ARROW = { up: '▲', down: '▼', flat: '' } as const
const WORD = { up: 'Up', down: 'Down', flat: 'Unchanged' } as const
const TEXT: Record<ChangeProps['kind'], (value: string) => string> = {
  inr: (value) => formatInr(value, { signed: true }),
  percent: (value) => formatPercent(value, { signed: true }),
  points: (value) => formatPoints(value),
  z: (value) => formatZ(value),
}

/**
 * The only way a gain or loss reaches the screen. It always carries a sign and an arrow, and
 * the colour is a third cue, so a colour-blind reader loses nothing (design system section 7).
 */
export function Change({ kind, value }: ChangeProps) {
  const sign = signOfDecimal(value)
  const text = TEXT[kind](value)
  return (
    <span className={`${styles.change} ${styles[sign]} tabular`}>
      <span className="sr-only">{WORD[sign]} </span>
      {sign !== 'flat' && (
        <span className={styles.arrow} aria-hidden>
          {ARROW[sign]}
        </span>
      )}
      {text}
    </span>
  )
}
