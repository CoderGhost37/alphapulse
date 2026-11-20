import { Bell, Gauge, Plug, Radio, Scale, type LucideIcon } from 'lucide-react'
import type { Plan } from './types'

/**
 * The parts of the System screen from the plan's "Nothing hidden" section that have no
 * backend endpoint yet. Each renders as a labelled empty state, so none can be mistaken
 * for a healthy system.
 */
export interface SystemSection {
  id: string
  title: string
  icon: LucideIcon
  shows: string
  arrives: Plan['arrives']
}

export const SYSTEM_SECTIONS: readonly SystemSection[] = [
  {
    id: 'connections',
    title: 'Connections',
    icon: Plug,
    shows: 'Upstox token status and expiry date. Groww login state and last sync.',
    arrives: [
      { item: 12, what: 'token handling and expiry reminders' },
      { item: 13, what: 'read-only broker wrappers' },
    ],
  },
  {
    id: 'rate-limits',
    title: 'Rate limits',
    icon: Gauge,
    shows: 'Use of each provider bucket against its limit, live.',
    arrives: [{ item: 13, what: 'rate buckets' }],
  },
  {
    id: 'websocket',
    title: 'WebSocket',
    icon: Radio,
    shows: 'Connected or not, subscribed symbols, ticks per minute and the last tick time.',
    arrives: [{ item: 26, what: 'the feed process' }],
  },
  {
    id: 'reconciliation',
    title: 'Reconciliation',
    icon: Scale,
    shows: 'For each holding, lots against the broker quantity.',
    arrives: [{ item: 14, what: 'holdings sync and reconciliation' }],
  },
  {
    id: 'notifications',
    title: 'Notification log',
    icon: Bell,
    shows: 'Every message sent, on which channel, and whether it was delivered.',
    arrives: [{ item: 21, what: 'notification channels and the log' }],
  },
]
