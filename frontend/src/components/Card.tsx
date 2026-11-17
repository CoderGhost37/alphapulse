import { useId, type ReactNode } from 'react'
import styles from './Card.module.css'

interface CardProps {
  title?: string
  description?: string
  actions?: ReactNode
  children: ReactNode
}

export function Card({ title, description, actions, children }: CardProps) {
  const headingId = useId()
  return (
    <section className={styles.card} aria-labelledby={title ? headingId : undefined}>
      {(title || actions) && (
        <header className={styles.header}>
          <div>
            {title && (
              <h2 id={headingId} className={styles.title}>
                {title}
              </h2>
            )}
            {description && <p className={styles.description}>{description}</p>}
          </div>
          {actions && <div className={styles.actions}>{actions}</div>}
        </header>
      )}
      {children}
    </section>
  )
}
