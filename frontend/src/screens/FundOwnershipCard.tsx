import { useFundOwnership } from '../api/fundOwnership'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { formatCrore, formatIstMonth, formatPercent, formatQuantity } from '../lib/format'
import styles from './DossierScreen.module.css'

export function FundOwnershipCard({ isin, symbol }: { isin: string; symbol: string | null }) {
  const ownership = useFundOwnership()
  const snapshot = ownership.data
  const position = snapshot?.positions.get(isin)
  const abundanceUrl = symbol
    ? `https://mfcalc.getabundance.in/stocks-in-funds/${encodeURIComponent(symbol)}`
    : 'https://mfcalc.getabundance.in/stocks-in-funds'
  return (
    <Card
      title="Fund ownership"
      description="Monthly disclosed mutual fund positions from amcs.fund. Research context, independent of your holdings and scores."
      actions={
        <Button onClick={() => void ownership.refetch()} disabled={ownership.isFetching}>
          {ownership.isFetching ? 'Loading ownership…' : snapshot ? 'Refresh ownership' : 'Load ownership'}
        </Button>
      }
    >
      <p className={styles.hint}>
        Load requests the full public stock snapshot from amcs.fund. AlphaPulse matches each company locally by ISIN.
      </p>
      {ownership.isError && (
        <p role="alert" className={styles.error}>
          Ownership could not be loaded. {snapshot ? 'The last loaded snapshot is still shown.' : 'Use the source links or try again.'}
        </p>
      )}
      {snapshot && (
        <>
          <p className={styles.detail}>Positions as of {formatIstMonth(`${snapshot.month}-01`)}.</p>
          {position ? (
            <dl className={styles.figures}>
              <div><dt>Disclosed holding</dt><dd>{formatCrore(position.holdingCrore)}</dd></div>
              <div><dt>Rank by holding value</dt><dd>{position.rank === null ? 'Unranked' : `#${formatQuantity(String(position.rank))}`}</dd></div>
              <div><dt>Of disclosed equity</dt><dd>{formatPercent(position.equityWeightPercent)}</dd></div>
              <div><dt>Schemes holding</dt><dd>{formatQuantity(String(position.schemeCount))}</dd></div>
              <div>
                <dt>Estimated net flow vs {formatIstMonth(`${snapshot.previousMonth}-01`)}</dt>
                <dd>{position.estimatedFlowCrore === null ? 'Unknown' : <Change kind="crore" value={position.estimatedFlowCrore} />}</dd>
              </div>
            </dl>
          ) : (
            <p className={styles.hint}>This snapshot has no record for this ISIN.</p>
          )}
          <p className={styles.hint}>
            Amounts are INR crore. Rank and equity weight use positive disclosed stock holdings in this snapshot.
            {' '}amcs.fund estimates flow from changes in disclosed share counts. Source compilation by amcs.fund from AMC monthly disclosures, AMFI and NSE/BSE.
          </p>
        </>
      )}
      <div className={styles.actions}>
        <a href="https://amcs.fund/stocks" target="_blank" rel="noreferrer">amcs.fund stock rankings</a>
        <a href="https://mfscanner.com/" target="_blank" rel="noreferrer">MFScanner screener</a>
        <a href={abundanceUrl} target="_blank" rel="noreferrer">{symbol ? 'Abundance company lookup' : 'Abundance stock screener'}</a>
      </div>
    </Card>
  )
}
