import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { ArrivesWith } from './ArrivesWith'
import styles from './PlannedScreen.module.css'
import type { PlannedEntry } from './types'

/** The honest placeholder for a screen whose data does not exist yet. It shows no numbers at all. */
export function PlannedScreen({ screen }: { screen: PlannedEntry }) {
  const { plan, icon, label } = screen
  return (
    <Page>
      <PageHeader title={label} description={plan.summary} />
      <EmptyState icon={icon} title="Nothing to show yet">
        <p>No data is loaded for this screen, and none is made up. It is built in the items below.</p>
        <ArrivesWith arrives={plan.arrives} />
      </EmptyState>
      <Card title="What will appear here">
        <ul className={styles.tiles}>
          {plan.will.map((tile) => (
            <li key={tile.label} className={styles.tile}>
              <p className={styles.tileLabel}>{tile.label}</p>
              <p className={styles.tileDetail}>{tile.detail}</p>
            </li>
          ))}
        </ul>
      </Card>
    </Page>
  )
}
