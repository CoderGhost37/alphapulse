import {
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleX,
  Clock,
  Scale,
  type LucideIcon,
} from 'lucide-react'
import { Badge } from './ui/badge'
import styles from './StatusBadge.module.css'

export type Status = 'ok' | 'warning' | 'error' | 'stale' | 'estimated' | 'unreconciled'

type Tone = 'good' | 'warn' | 'bad' | 'info'

// Every status has its own icon and word, so colour is never the only cue.
const STATUS: Record<Status, { label: string; icon: LucideIcon; tone: Tone }> = {
  ok: { label: 'OK', icon: CircleCheck, tone: 'good' },
  warning: { label: 'Warning', icon: CircleAlert, tone: 'warn' },
  error: { label: 'Error', icon: CircleX, tone: 'bad' },
  stale: { label: 'Stale', icon: Clock, tone: 'warn' },
  estimated: { label: 'Estimated', icon: CircleDashed, tone: 'info' },
  unreconciled: { label: 'Unreconciled', icon: Scale, tone: 'warn' },
}

interface StatusBadgeProps {
  status: Status
  /** Replaces the default word, for example "Degraded" on a warning. */
  label?: string
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  const { label: defaultLabel, icon: Icon, tone } = STATUS[status]
  return (
    <Badge className={styles[tone]} data-status={status}>
      <Icon size={12} aria-hidden />
      {label ?? defaultLabel}
    </Badge>
  )
}
