import type { ReactNode } from 'react'
import styles from './Ledger.module.css'
import desk from './TaxDeskScreen.module.css'

/** A figure on the Tax lot desk that opens its working. */
export function Figure({ open, name, children, inline = false }: { open: () => void; name: string; children: ReactNode; inline?: boolean }) {
  return (
    <button type="button" className={inline ? `${styles.figure} ${desk.inline}` : styles.figure} onClick={open} aria-label={name}>
      {children}
    </button>
  )
}
