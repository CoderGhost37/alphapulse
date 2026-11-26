import { formatCrore, formatInr, formatPercent, formatPoints, formatZ, signOfDecimal } from '../lib/format'
import styles from './Change.module.css'

interface ChangeProps {
  kind: 'inr' | 'crore' | 'percent' | 'points' | 'z'
  /** A decimal string from the API. Crore amounts are in crore; percent values and percentage points in percent units. */
  value: string
  /** Places shown for a percent. Two unless set. */
  decimals?: number
}

const ARROW = { up: '▲', down: '▼', flat: '' } as const
const WORD = { up: 'Up', down: 'Down', flat: 'Unchanged' } as const
const TEXT: Record<ChangeProps['kind'], (value: string, decimals?: number) => string> = {
  inr: (value) => formatInr(value, { signed: true }),
  crore: (value) => formatCrore(value, { signed: true }),
  percent: (value, decimals) => formatPercent(value, { signed: true, decimals }),
  points: (value) => formatPoints(value),
  z: (value) => formatZ(value),
}

/**
 * The only way a gain or loss reaches the screen. It always carries a sign and an arrow, and
 * the colour is a third cue, so a colour-blind reader loses nothing (design system section 7).
 */
export function Change({ kind, value, decimals }: ChangeProps) {
  const sign = signOfDecimal(value)
  const text = TEXT[kind](value, decimals)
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
