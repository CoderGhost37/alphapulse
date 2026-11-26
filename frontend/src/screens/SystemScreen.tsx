import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { AuditCard } from './AuditCard'
import { CalendarCard } from './CalendarCard'
import { ConnectionsCard } from './ConnectionsCard'
import { FeedCard } from './FeedCard'
import { JobsCard } from './JobsCard'
import { RawDataCard } from './RawDataCard'
import { SessionsCard } from './SessionsCard'
import { SpendCard } from './SpendCard'
import { SystemHealth } from './SystemHealth'

export function SystemScreen() {
  return (
    <Page>
      <PageHeader
        title="System"
        description="What the app is doing, and whether you can trust what it shows. Parts that have no data yet say so instead of looking healthy."
      />
      <SystemHealth />
      <PortfolioOnly>
        <ConnectionsCard />
      </PortfolioOnly>
      <FeedCard />
      <JobsCard />
      <SpendCard />
      <CalendarCard />
      <PortfolioOnly>
        <RawDataCard />
        <AuditCard />
      </PortfolioOnly>
      <SessionsCard />
    </Page>
  )
}
