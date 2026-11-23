import { Activity } from 'lucide-react'
import styles from './Logo.module.css'

/** A text lockup. The logo in docs/brand is a concept, not a final mark, so this stays plain. */
export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className={styles.logo}>
      <span className={styles.mark} aria-hidden>
        <Activity size={16} strokeWidth={2.25} />
      </span>
      {!compact && (
        <span className={styles.word}>
          Alpha<span className={styles.pulse}>Pulse</span>
        </span>
      )}
    </span>
  )
}
