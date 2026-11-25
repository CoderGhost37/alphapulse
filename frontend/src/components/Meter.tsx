import styles from './Meter.module.css'

interface MeterProps {
  /** Names the meter for screen readers, such as `Allowance used`. */
  label: string
  /** How much is used and of how much, as decimal text. Drawing only. */
  value: string
  max: string
  /** What a screen reader says for the value, such as `₹95,000 of ₹1,25,000`. */
  valueText: string
}

/** A bar filled to how much of a whole is used. */
export function Meter({ label, value, max, valueText }: MeterProps) {
  const whole = Number(max)
  const used = Math.min(Math.max(Number(value), 0), whole)
  const width = whole <= 0 ? 0 : (used / whole) * 100
  return (
    <div className={styles.meter} role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={whole} aria-valuenow={used} aria-valuetext={valueText}>
      <svg width="100%" height="10" aria-hidden>
        <rect className={styles.track} x="0" y="0" width="100%" height="10" rx="5" />
        {width > 0 && <rect className={styles.fill} x="0" y="0" width={`${width}%`} height="10" rx="5" />}
      </svg>
    </div>
  )
}
