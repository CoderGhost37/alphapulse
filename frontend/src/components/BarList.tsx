import type { ReactNode } from 'react'
import { formatPercent } from '../lib/format'
import styles from './BarList.module.css'

export interface BarItem {
  key: string
  label: string
  /** The item's share in percent units, as text. Its bar is drawn against the largest item. */
  percent: string
  /** What sits beside the percent, such as an amount or a gain. */
  detail?: ReactNode
}

interface BarListProps {
  /** Names the list for screen readers. */
  label: string
  items: readonly BarItem[]
}

/**
 * Horizontal bars, largest first as given, each labelled directly with its name and percent, so
 * the bars only repeat what the text says.
 */
export function BarList({ label, items }: BarListProps) {
  const largest = Math.max(...items.map((item) => Number(item.percent)), 0)
  return (
    <ul className={styles.list} aria-label={label}>
      {items.map((item) => {
        const width = largest === 0 ? 0 : (Number(item.percent) / largest) * 100
        return (
          <li key={item.key} className={styles.item}>
            <span className={styles.label}>{item.label}</span>
            <span className={`${styles.percent} tabular`}>{formatPercent(item.percent, { decimals: 1 })}</span>
            {item.detail !== undefined && <span className={`${styles.detail} tabular`}>{item.detail}</span>}
            <svg className={styles.bar} width="100%" height="6" aria-hidden>
              <rect className={styles.track} x="0" y="0" width="100%" height="6" rx="3" />
              <rect className={styles.fill} x="0" y="0" width={`${Math.max(width, 1)}%`} height="6" rx="3" />
            </svg>
          </li>
        )
      })}
    </ul>
  )
}
