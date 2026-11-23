import { Link } from 'react-router'
import { Card } from '../components/Card'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import styles from './AdvancedListScreen.module.css'
import { ADVANCED } from './registry'

export function AdvancedListScreen() {
  return (
    <Page>
      <PageHeader
        title="Advanced"
        description="Research tools kept out of the sidebar. Open one when you want the detail behind a number or an alert."
      />
      <Card>
        <ul className={styles.list} aria-label="Advanced screens">
          {ADVANCED.map((screen) => (
            <li key={screen.id} className={styles.item}>
              <Link to={screen.path} className={styles.link}>
                {screen.label}
              </Link>
              <p className={styles.purpose}>{screen.purpose}</p>
            </li>
          ))}
        </ul>
      </Card>
    </Page>
  )
}
