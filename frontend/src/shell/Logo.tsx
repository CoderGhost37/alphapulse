import { Activity } from 'lucide-react'
import styles from './Logo.module.css'

/**
 * A text lockup. The logo in docs/brand is a concept, not a final mark, so this stays plain.
 * `compact` fades the word and keeps it in place, so the sidebar can animate between the two.
 */
export function Logo({ compact = false }: { compact?: boolean }) {
  return (
    <span className={styles.logo} data-compact={compact}>
      <span className={styles.mark} aria-hidden>
        <Activity size={16} strokeWidth={2.25} />
      </span>
      <span className={styles.word}>
        Alpha<span className={styles.pulse}>Pulse</span>
      </span>
    </span>
  )
}
