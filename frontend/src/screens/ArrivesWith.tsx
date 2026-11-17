import styles from './ArrivesWith.module.css'
import type { Plan } from './types'

/** Names the build-order items of docs/plan-fable.md that deliver a piece of the app. */
export function ArrivesWith({ arrives }: { arrives: Plan['arrives'] }) {
  return (
    <ul className={styles.list}>
      {arrives.map(({ item, what }) => (
        <li key={item} className={styles.row}>
          <span className={`${styles.item} tabular`}>Item {item}</span>
          <span>{what}</span>
        </li>
      ))}
    </ul>
  )
}
