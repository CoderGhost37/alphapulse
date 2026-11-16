import { SearchX } from 'lucide-react'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'

export function NotFoundScreen() {
  return (
    <Page>
      <PageHeader title="Page not found" />
      <EmptyState icon={SearchX} title="There is no screen at this address">
        Pick one from the menu.
      </EmptyState>
    </Page>
  )
}
