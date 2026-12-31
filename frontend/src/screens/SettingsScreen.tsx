import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { AlertChannelsCard } from './AlertChannelsCard'
import { EtfsCard } from './EtfsCard'
import { ExitLoadsCard } from './ExitLoadsCard'
import { PortfolioLockCard } from './PortfolioLockCard'
import { SchemeClassesCard } from './SchemeClassesCard'
import { TaxProfileCard } from './TaxProfileCard'
import { TaxRulesCard } from './TaxRulesCard'

export function SettingsScreen() {
  return (
    <Page>
      <PageHeader
        title="Settings"
        description="Your tax profile, the tax rules the app uses, each fund's tax class, the exit loads you entered, the gold and silver ETFs you track and where each alert is sent."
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
      <PortfolioOnly>
        <AlertChannelsCard />
      </PortfolioOnly>
    </Page>
  )
}
