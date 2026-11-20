import {
  Briefcase,
  ClipboardCheck,
  Eye,
  Funnel,
  FileSearch,
  FileText,
  Globe,
  HeartPulse,
  Inbox,
  Layers,
  LayoutDashboard,
  Lightbulb,
  ListChecks,
  Newspaper,
  Receipt,
  Settings,
  SlidersHorizontal,
  Upload,
} from 'lucide-react'
import { CandidatesScreen } from './CandidatesScreen'
import { MarketScreen } from './MarketScreen'
import { ReviewScreen } from './ReviewScreen'
import { SectorsScreen } from './SectorsScreen'
import { SourcesScreen } from './SourcesScreen'
import { SystemScreen } from './SystemScreen'
import { ThemesScreen } from './ThemesScreen'
import { UniverseScreen } from './UniverseScreen'
import type { NavGroup, Screen } from './types'

export const NAV_GROUPS: readonly { id: NavGroup; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'portfolio', label: 'Portfolio' },
  { id: 'signals', label: 'Signals' },
  { id: 'research', label: 'Research' },
  { id: 'system', label: 'System' },
]

/**
 * The one list of v1 screens, in navigation order. The router and the nav both read it,
 * so a screen cannot exist in one and not the other.
 */
export const SCREENS = [
  {
    id: 'today',
    path: '/',
    label: 'Today',
    icon: LayoutDashboard,
    group: 'overview',
    status: 'planned',
    plan: {
      summary: 'Where the book stands today, and what needs a decision.',
      will: [
        { label: 'Portfolio value', detail: 'Stocks, funds, gold and silver together, with source and as-of date.' },
        { label: 'Day change', detail: 'Signed amount and percent, each with an arrow.' },
        { label: 'Open suggestions', detail: 'Items your own rules raised that are waiting on you.' },
        { label: 'Data health', detail: 'Stale prices, failed jobs and unreconciled holdings at a glance. India VIX if Upstox serves it.' },
      ],
      arrives: [
        { item: 11, what: 'fund value and day change' },
        { item: 15, what: 'equity valuation' },
        { item: 22, what: 'open suggestions' },
        { item: 24, what: 'India VIX and the macro strip' },
      ],
    },
  },
  {
    id: 'holdings',
    path: '/holdings',
    label: 'Holdings',
    icon: Briefcase,
    group: 'portfolio',
    status: 'planned',
    plan: {
      summary: 'Every position in one table, from stocks to funds to gold and silver ETFs.',
      will: [
        { label: 'Positions', detail: 'Quantity, average cost, last price or NAV, value, day and total P&L.' },
        { label: 'Lots and XIRR', detail: 'Open lots per holding and money-weighted return.' },
        { label: 'Weights', detail: 'Allocation across asset types.' },
        { label: 'Reconciliation', detail: 'Lots against broker quantity, and an Estimated badge on SIP units not yet confirmed by a statement.' },
      ],
      arrives: [
        { item: 11, what: 'fund holdings, cash flows and XIRR' },
        { item: 14, what: 'equity lots and reconciliation' },
        { item: 15, what: 'unified holdings with weights' },
      ],
    },
  },
  {
    id: 'watchlist',
    path: '/watchlist',
    label: 'Watchlist',
    icon: Eye,
    group: 'portfolio',
    status: 'planned',
    plan: {
      summary: 'Live tiles for the symbols you follow during market hours.',
      will: [
        { label: 'Live tiles', detail: 'Last price from the Upstox WebSocket, with a "stale since" marker when ticks stop.' },
        { label: 'Short-term positions', detail: 'Stop level and distance to it.' },
      ],
      arrives: [
        { item: 25, what: 'watchlist model and screen' },
        { item: 27, what: 'live tiles over server-sent events' },
        { item: 28, what: 'stop and trailing-stop suggestions' },
      ],
    },
  },
  {
    id: 'tax-lots',
    path: '/tax-lots',
    label: 'Tax lot desk',
    icon: Receipt,
    group: 'portfolio',
    status: 'planned',
    plan: {
      summary: 'See what a sale would cost in tax before you place it yourself.',
      will: [
        { label: 'Sell preview', detail: 'Lots consumed, holding period, estimated tax and exit load, at full precision.' },
        { label: 'Realised gains', detail: 'Gains for the financial year by lot.' },
      ],
      arrives: [
        { item: 16, what: 'tax rules and holding-period maths' },
        { item: 17, what: 'sell preview API and this screen' },
        { item: 18, what: 'corporate actions and the realised-gains report' },
      ],
    },
  },
  {
    id: 'import',
    path: '/import',
    label: 'Import',
    icon: Upload,
    group: 'portfolio',
    status: 'planned',
    plan: {
      summary: 'Bring in the data that no API gives you.',
      will: [
        { label: 'CAS upload', detail: 'CAMS or KFintech statements, reconciled against units per folio.' },
        { label: 'Trade history upload', detail: 'Groww trade exports.' },
        { label: 'Manual entry', detail: 'Lots and corporate actions you add by hand, each recorded in the audit log.' },
      ],
      arrives: [
        { item: 10, what: 'CAS import to FIFO lots' },
        { item: 14, what: 'trade history import' },
        { item: 18, what: 'manual corporate-action entry' },
      ],
    },
  },
  {
    id: 'suggestions',
    path: '/suggestions',
    label: 'Suggestions',
    icon: Inbox,
    group: 'signals',
    status: 'planned',
    plan: {
      summary: 'Rule-based suggestions, each traceable to the rule you switched on.',
      will: [
        { label: 'Inbox', detail: 'The rule that fired, its parameters, the exact inputs, a chart marking the trigger and the tax preview.' },
        { label: 'Journal', detail: 'What happened 1, 5 and 20 sessions after each suggestion.' },
      ],
      arrives: [
        { item: 21, what: 'suggestions and notification channels' },
        { item: 22, what: 'inbox, journal and position-size calculator' },
      ],
    },
  },
  {
    id: 'rules',
    path: '/rules',
    label: 'Rules',
    icon: SlidersHorizontal,
    group: 'signals',
    status: 'planned',
    plan: {
      summary: 'The rules behind every suggestion, editable and labelled.',
      will: [
        { label: 'Rule editor', detail: 'Parameters you can change, with the effect shown before you save.' },
        { label: 'Presets', detail: 'Labelled starting points such as an EMA cross. Nothing is on until you switch it on.' },
      ],
      arrives: [
        { item: 19, what: 'indicator module' },
        { item: 20, what: 'rule schema and engine' },
        { item: 22, what: 'rule editor with presets' },
      ],
    },
  },
  {
    id: 'dossier',
    path: '/dossier',
    label: 'Dossier',
    icon: FileSearch,
    group: 'research',
    status: 'planned',
    plan: {
      summary: 'Everything about one stock, ETF or scheme on a single page.',
      will: [
        { label: 'Chart', detail: 'Candles with the indicators you choose.' },
        { label: 'Fundamentals', detail: 'Upstox fundamentals and shareholding against a sector benchmark.' },
        { label: 'News', detail: 'The last 7 days for this instrument.' },
        { label: 'Your side', detail: 'Lots, suggestions and thesis notes.' },
      ],
      arrives: [{ item: 23, what: 'fundamentals ingest and the Dossier screen' }],
    },
  },
  {
    id: 'market',
    path: '/market',
    label: 'Market',
    icon: Globe,
    group: 'research',
    status: 'live',
    component: MarketScreen,
  },
  {
    id: 'sectors',
    path: '/sectors',
    label: 'Sectors',
    icon: Layers,
    group: 'research',
    status: 'live',
    component: SectorsScreen,
  },
  {
    id: 'screen',
    path: '/screen',
    label: 'Screen',
    icon: Funnel,
    group: 'research',
    status: 'live',
    component: UniverseScreen,
  },
  {
    id: 'candidates',
    path: '/candidates',
    label: 'Candidates',
    icon: ListChecks,
    group: 'research',
    status: 'live',
    component: CandidatesScreen,
  },
  {
    id: 'sources',
    path: '/sources',
    label: 'Sources',
    icon: FileText,
    group: 'research',
    status: 'live',
    component: SourcesScreen,
  },
  {
    id: 'themes',
    path: '/themes',
    label: 'Themes',
    icon: Lightbulb,
    group: 'research',
    status: 'live',
    component: ThemesScreen,
  },
  {
    id: 'review',
    path: '/review',
    label: 'Review',
    icon: ClipboardCheck,
    group: 'research',
    status: 'live',
    component: ReviewScreen,
  },
  {
    id: 'news',
    path: '/news',
    label: 'News',
    icon: Newspaper,
    group: 'research',
    status: 'planned',
    plan: {
      summary: 'News for what you hold and watch.',
      will: [
        { label: 'Holdings and watchlist feed', detail: 'Items matched to your instruments.' },
        { label: 'Official RSS', detail: 'Exchange and regulator feeds. No scraping.' },
      ],
      arrives: [{ item: 24, what: 'macro strip, Market screen and News feed' }],
    },
  },
  {
    id: 'system',
    path: '/system',
    label: 'System',
    icon: HeartPulse,
    group: 'system',
    status: 'live',
    component: SystemScreen,
  },
  {
    id: 'settings',
    path: '/settings',
    label: 'Settings',
    icon: Settings,
    group: 'system',
    status: 'planned',
    plan: {
      summary: 'Your tax profile, indicator defaults, channels and tokens.',
      will: [
        { label: 'Tax profile', detail: 'Residency and slab.' },
        { label: 'Indicator defaults', detail: 'The parameters rules start from.' },
        { label: 'Channels', detail: 'Where suggestions are sent.' },
        { label: 'Tokens', detail: 'Broker token status, and a revoke-and-stop button that wipes stored tokens and pauses broker jobs.' },
      ],
      arrives: [
        { item: 12, what: 'token handling and revoke-and-stop' },
        { item: 16, what: 'tax profile' },
        { item: 21, what: 'notification channels' },
      ],
    },
  },
] as const satisfies readonly Screen[]

export type ScreenId = (typeof SCREENS)[number]['id']

export function screenForPath(pathname: string): Screen | undefined {
  const normalised = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
  return SCREENS.find((screen) => screen.path === normalised)
}

export function screensInGroup(group: NavGroup): Screen[] {
  return SCREENS.filter((screen) => screen.group === group)
}
