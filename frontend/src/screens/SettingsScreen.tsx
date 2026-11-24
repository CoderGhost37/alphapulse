import { Bell, KeyRound, SlidersHorizontal } from 'lucide-react'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { ArrivesWith } from './ArrivesWith'
import { EtfsCard } from './EtfsCard'
import { ExitLoadsCard } from './ExitLoadsCard'
import { PortfolioLockCard } from './PortfolioLockCard'
import { SchemeClassesCard } from './SchemeClassesCard'
import styles from './Settings.module.css'
import { TaxProfileCard } from './TaxProfileCard'
import { TaxRulesCard } from './TaxRulesCard'
import type { Plan } from './types'

const PLANNED: readonly { title: string; icon: typeof Bell; shows: string; arrives: Plan['arrives'] }[] = [
  {
    title: 'Indicator defaults',
    icon: SlidersHorizontal,
    shows: 'The parameters rules start from.',
    arrives: [{ item: 22, what: 'rule editor with presets' }],
  },
  {
    title: 'Channels',
    icon: Bell,
    shows: 'Where suggestions are sent.',
    arrives: [{ item: 21, what: 'notification channels' }],
  },
  {
    title: 'Tokens',
    icon: KeyRound,
    shows: 'Broker token status, and a revoke-and-stop button that wipes stored tokens and pauses broker jobs.',
    arrives: [{ item: 12, what: 'token handling and revoke-and-stop' }],
  },
]

export function SettingsScreen() {
  return (
    <Page>
      <PageHeader
        title="Settings"
        description="Your tax profile, the tax rules the app uses, each fund's tax class, the exit loads you entered and the gold and silver ETFs you track. Parts that are not built yet say so."
      />
      <PortfolioLockCard />
      <PortfolioOnly>
        <TaxProfileCard />
      </PortfolioOnly>
      <TaxRulesCard />
      <SchemeClassesCard />
      <PortfolioOnly>
        <ExitLoadsCard />
      </PortfolioOnly>
      <EtfsCard />
      <div className={styles.grid}>
        {PLANNED.map((section) => (
          <Card key={section.title} title={section.title}>
            <EmptyState compact icon={section.icon} title="Not available yet">
              <p>{section.shows}</p>
              <ArrivesWith arrives={section.arrives} />
            </EmptyState>
          </Card>
        ))}
      </div>
    </Page>
  )
}
