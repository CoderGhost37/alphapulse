import { useId, type ReactNode } from 'react'
import { Card as CardPrimitive, CardAction, CardDescription, CardHeader, CardTitle } from './ui/card'

interface CardProps {
  title?: string
  description?: string
  actions?: ReactNode
  children: ReactNode
  className?: string
}

export function Card({ title, description, actions, children, className }: CardProps) {
  const headingId = useId()
  return (
    <CardPrimitive className={className} aria-labelledby={title ? headingId : undefined}>
      {(title || actions) && (
        <CardHeader>
          <div>
            {title && <CardTitle id={headingId}>{title}</CardTitle>}
            {description && <CardDescription>{description}</CardDescription>}
          </div>
          {actions && <CardAction>{actions}</CardAction>}
        </CardHeader>
      )}
      {children}
    </CardPrimitive>
  )
}
