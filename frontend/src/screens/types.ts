import type { LucideIcon } from 'lucide-react'
import type { ComponentType } from 'react'

export type NavGroup = 'overview' | 'portfolio' | 'signals' | 'research' | 'system'

/** What an unbuilt part will hold, and which build-order items of docs/plan-fable.md deliver it. */
export interface Plan {
  summary: string
  will: readonly { label: string; detail: string }[]
  arrives: readonly { item: number; what: string }[]
}

export interface Screen {
  id: string
  path: string
  label: string
  icon: LucideIcon
  group: NavGroup
  component: ComponentType
  /** A path segment after `path` that the screen reads, such as an ISIN. */
  param?: string
}
