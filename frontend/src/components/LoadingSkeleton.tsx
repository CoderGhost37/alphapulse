import type { ReactNode } from 'react'
import styles from './LoadingSkeleton.module.css'

type Shape = 'table' | 'list' | 'form' | 'chart' | 'summary' | 'text' | 'checklist' | 'allocation'

const cells: Record<Shape, readonly number[]> = {
  table: [4, 4, 4, 4, 4],
  list: [2, 2, 2, 2],
  checklist: [3, 3, 3],
  form: [1, 1, 1],
  chart: [1, 1],
  summary: [3],
  allocation: [1, 1],
  text: [1, 1, 1],
}

interface Props {
  children: ReactNode
  shapes: readonly Shape[]
  layoutClassName?: string
}

export function LoadingSkeleton({ children, shapes, layoutClassName }: Props) {
  return (
    <div role="status" className={styles.status}>
      <span className={styles.label}>{children}</span>
      <div aria-hidden="true" className={layoutClassName ?? styles.stack}>
        {shapes.map((shape, section) => (
          <div key={section} className={styles.block} data-shape={shape}>
            {cells[shape].map((count, row) => (
              <div className={styles.row} key={row}>
                {Array.from({ length: count }, (_, cell) => <i key={cell} />)}
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}
