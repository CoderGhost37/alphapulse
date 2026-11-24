import type { LucideIcon } from 'lucide-react'
import type { ComponentType } from 'react'

/** What an unbuilt part will hold, and which build-order items of docs/plan-fable.md deliver it. */
export interface Plan {
  summary: string
  will: readonly { label: string; detail: string }[]
  arrives: readonly { item: number; what: string }[]
}

/**
 * Set on a screen that shows the portfolio: holdings, trades, gains, tax, or what to do about
 * a holding. The router puts it behind the portfolio lock.
 */
interface Lockable {
  locked?: true
}

/** The first tab of a section, shown at the section's own path. */
export interface FirstTab extends Lockable {
  id: string
  label: string
  component: ComponentType
}

/** A later tab, shown at the section's path and then its segment, such as `/portfolio/tax`. */
export interface LaterTab extends FirstTab {
  segment: string
}

export type Tab = FirstTab | LaterTab

/** A sidebar link to one screen. */
export interface SidebarScreen extends Lockable {
  kind: 'screen'
  id: string
  path: string
  label: string
  icon: LucideIcon
  component: ComponentType
}

/** A sidebar link to screens shown as tabs. */
export interface SidebarTabs {
  kind: 'tabs'
  id: string
  path: string
  label: string
  icon: LucideIcon
  tabs: readonly [FirstTab, ...LaterTab[]]
}

/** A screen kept out of the sidebar, still at its own path, and listed on Settings, Advanced. */
export interface AdvancedScreen extends Lockable {
  kind: 'advanced'
  id: string
  path: string
  label: string
  /** One plain line on what the screen is for. */
  purpose: string
  component: ComponentType
  /** A path segment after `path` that the screen reads, such as an ISIN. */
  param?: string
}

export type Entry = SidebarScreen | SidebarTabs | AdvancedScreen

/** One address the app renders a screen at, with the label its title and heading use. */
export interface Destination {
  path: string
  label: string
  param?: string
}
