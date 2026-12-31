import { Bell, Briefcase, CalendarCheck, CalendarDays, ChartLine, ChartNoAxesColumnIncreasing, LayoutDashboard, Layers, PiggyBank, Settings } from 'lucide-react'
import { AdvancedListScreen } from './AdvancedListScreen'
import { BacktestingScreen } from './BacktestingScreen'
import { CandidatesScreen } from './CandidatesScreen'
import { DossierScreen } from './DossierScreen'
import { FundPicksScreen } from './FundPicksScreen'
import { FundsScreen } from './FundsScreen'
import { HoldingsScreen } from './HoldingsScreen'
import { JournalScreen } from './JournalScreen'
import { MarketScreen } from './MarketScreen'
import { MutualFundsScreen } from './MutualFundsScreen'
import { NewsScreen } from './NewsScreen'
import { OverviewScreen } from './OverviewScreen'
import { PositionsScreen } from './PositionsScreen'
import { RulesScreen } from './RulesScreen'
import { SectorsScreen } from './SectorsScreen'
import { SettingsScreen } from './SettingsScreen'
import { BoughtMoreStrategy, DailyStrategy, FundPicksStrategy, MidcapStrategy, SectorStrategy, Trend20Strategy } from './StrategiesScreen'
import { SuggestionsScreen } from './SuggestionsScreen'
import { SystemScreen } from './SystemScreen'
import { TaxDeskScreen } from './TaxDeskScreen'
import { TodayScreen } from './TodayScreen'
import { MidcapTrendScreen, TrendCalmScreen } from './TrendCalmScreen'
import { TrendTodayScreen } from './TrendTodayScreen'
import { UniverseScreen } from './UniverseScreen'
import { WatchlistScreen } from './WatchlistScreen'
import type { Destination, Entry, SidebarTabs, Tab } from './types'

/**
 * The one list of screens. The sidebar shows the `screen` and `tabs` entries in this order,
 * the router serves every entry and tab, and Settings, Advanced lists the `advanced` entries.
 */
export const ENTRIES: readonly Entry[] = [
  {
    kind: 'screen',
    id: 'today',
    path: '/',
    label: 'Today',
    icon: CalendarDays,
    component: TodayScreen,
    locked: true,
  },
  {
    kind: 'screen',
    id: 'trendtoday',
    path: '/trend-20-today',
    label: 'Trend 20 Today',
    icon: CalendarCheck,
    component: TrendTodayScreen,
    locked: true,
  },
  {
    kind: 'screen',
    id: 'overview',
    path: '/overview',
    label: 'Overview',
    icon: LayoutDashboard,
    component: OverviewScreen,
    locked: true,
  },
  {
    kind: 'tabs',
    id: 'strategies',
    path: '/strategies',
    label: 'Strategies',
    icon: Layers,
    tabs: [
      { id: 'trend20', label: 'Trend 20', component: Trend20Strategy },
      { id: 'midcap20', segment: 'midcap-trend-20', label: 'Midcap Trend 20', component: MidcapStrategy },
      { id: 'fundpicks', segment: 'fund-picks', label: 'Fund picks', component: FundPicksStrategy },
      { id: 'boughtmore', segment: 'bought-more', label: 'Bought more', component: BoughtMoreStrategy },
      { id: 'daily', segment: 'daily-calls', label: 'Daily calls', component: DailyStrategy, locked: true },
      { id: 'sectormodel', segment: 'sector-model', label: 'Sector model', component: SectorStrategy },
    ],
  },
  {
    kind: 'screen',
    id: 'backtesting',
    path: '/backtesting',
    label: 'Backtesting',
    icon: ChartNoAxesColumnIncreasing,
    component: BacktestingScreen,
  },
  {
    kind: 'screen',
    id: 'mutualfunds',
    path: '/mutual-funds',
    label: 'Mutual funds',
    icon: PiggyBank,
    component: MutualFundsScreen,
    locked: true,
  },
  {
    kind: 'tabs',
    id: 'portfolio',
    path: '/portfolio',
    label: 'Portfolio',
    icon: Briefcase,
    tabs: [
      { id: 'holdings', label: 'Holdings', component: HoldingsScreen, locked: true },
      { id: 'positions', segment: 'positions', label: 'Positions', component: PositionsScreen, locked: true },
      { id: 'tax', segment: 'tax', label: 'Tax', component: TaxDeskScreen, locked: true },
    ],
  },
  {
    kind: 'tabs',
    id: 'market',
    path: '/market',
    label: 'Market',
    icon: ChartLine,
    tabs: [
      { id: 'market', label: 'Market', component: MarketScreen },
      { id: 'news', segment: 'news', label: 'News', component: NewsScreen },
    ],
  },
  {
    kind: 'screen',
    id: 'alerts',
    path: '/alerts',
    label: 'Alerts',
    icon: Bell,
    component: SuggestionsScreen,
    locked: true,
  },
  {
    kind: 'tabs',
    id: 'settings',
    path: '/settings',
    label: 'Settings',
    icon: Settings,
    tabs: [
      { id: 'settings', label: 'Settings', component: SettingsScreen },
      { id: 'system', segment: 'system', label: 'System', component: SystemScreen },
      { id: 'advanced', segment: 'advanced', label: 'Advanced', component: AdvancedListScreen },
    ],
  },
  {
    kind: 'advanced',
    id: 'picks',
    path: '/picks',
    label: 'Fund picks',
    purpose: 'The 25 stocks India’s fund managers hold most, and the stocks they kept buying. A summary is on Strategies.',
    component: FundPicksScreen,
  },
  {
    kind: 'advanced',
    id: 'trendcalm',
    path: '/trend-20',
    label: 'Trend 20',
    purpose: 'Trend 20’s 20 stocks, what to do about them for an amount you set, and its full record. A summary is on Strategies.',
    component: TrendCalmScreen,
  },
  {
    kind: 'advanced',
    id: 'midcaptrend',
    path: '/midcap-trend-20',
    label: 'Midcap Trend 20',
    purpose: 'Midcap Trend 20’s 20 stocks, what to do about them for an amount you set, and its full record. A summary is on Strategies.',
    component: MidcapTrendScreen,
  },
  {
    kind: 'advanced',
    id: 'dossier',
    path: '/dossier',
    label: 'Dossier',
    purpose: 'One company on one page: how it compares with others in its sector, what its price assumes and its warning signs.',
    component: DossierScreen,
    param: 'isin',
  },
  {
    kind: 'advanced',
    id: 'funds',
    path: '/funds',
    label: 'Funds',
    purpose: 'Every mutual fund scheme, compared on what it costs and how it has returned.',
    component: FundsScreen,
    param: 'code',
  },
  {
    kind: 'advanced',
    id: 'watchlist',
    path: '/watchlist',
    label: 'Watchlist',
    purpose: 'The companies you keep an eye on, with their latest prices.',
    component: WatchlistScreen,
  },
  {
    kind: 'advanced',
    id: 'rules',
    path: '/rules',
    label: 'Rules',
    purpose: 'The rules that raise alerts, and each time one did.',
    component: RulesScreen,
    locked: true,
  },
  {
    kind: 'advanced',
    id: 'sectors',
    path: '/sectors',
    label: 'Sectors',
    purpose: 'How each sector scores, and which sector each company belongs to.',
    component: SectorsScreen,
  },
  {
    kind: 'advanced',
    id: 'screen',
    path: '/screen',
    label: 'Screen',
    purpose: 'Narrows the Nifty 500 down to a short list worth a closer look.',
    component: UniverseScreen,
  },
  {
    kind: 'advanced',
    id: 'candidates',
    path: '/candidates',
    label: 'Candidates',
    purpose: 'The companies you are looking into, with your notes and decision on each.',
    component: CandidatesScreen,
  },
  {
    kind: 'advanced',
    id: 'journal',
    path: '/journal',
    label: 'Journal',
    purpose: 'Every research decision you took, and how the price moved after it.',
    component: JournalScreen,
  },
]

export const SIDEBAR = ENTRIES.filter((entry) => entry.kind !== 'advanced')

export const ADVANCED = ENTRIES.filter((entry) => entry.kind === 'advanced')

/** Whether everything the entry leads to sits behind the portfolio lock. */
export function showsOnlyPortfolio(entry: Entry): boolean {
  return entry.kind === 'tabs' ? entry.tabs.every((tab) => tab.locked) : entry.locked === true
}

export function tabPath(section: SidebarTabs, tab: Tab): string {
  return 'segment' in tab ? `${section.path}/${tab.segment}` : section.path
}

/** Every address with a screen: each sidebar screen, each tab and each advanced screen. */
export const DESTINATIONS: readonly Destination[] = ENTRIES.flatMap((entry): Destination[] => {
  switch (entry.kind) {
    case 'screen':
      return [{ path: entry.path, label: entry.label }]
    case 'tabs':
      return entry.tabs.map((tab) => ({ path: tabPath(entry, tab), label: tab.label }))
    case 'advanced':
      return [{ path: entry.path, label: entry.label, param: entry.param }]
  }
})

export function destinationForPath(pathname: string): Destination | undefined {
  const normalised = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
  return DESTINATIONS.find(
    (destination) =>
      destination.path === normalised ||
      (destination.param !== undefined &&
        normalised.startsWith(`${destination.path}/`) &&
        !normalised.slice(destination.path.length + 1).includes('/')),
  )
}
