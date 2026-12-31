import { Newspaper } from 'lucide-react'
import { useId } from 'react'
import { useSearchParams } from 'react-router'
import { usePortfolioAccess } from '../api/auth'
import { NEWS_DAYS, useNews, type NewsFollowed, type NewsSource, type NewsSourceInfo } from '../api/news'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { AccessUnread } from '../shell/PortfolioGate'
import { STATE_NAMES } from './candidateLabels'
import { NewsList } from './NewsList'
import styles from './NewsScreen.module.css'

const ALL = ''

function followedText(name: NewsFollowed): string {
  const why = [
    name.held ? 'held' : null,
    name.watched ? 'watchlist' : null,
    name.candidate_state ? STATE_NAMES[name.candidate_state].toLowerCase() : null,
  ]
  const reasons = [...new Set(why.filter((reason) => reason !== null))].join(', ')
  return `${name.symbol ?? name.name} (${reasons})`
}

function SourceFilter({
  sources,
  chosen,
  onChoose,
}: {
  sources: readonly NewsSourceInfo[]
  chosen: NewsSource | null
  onChoose: (source: NewsSource | null) => void
}) {
  const labelId = useId()
  const options: readonly { id: NewsSource | null; label: string }[] = [
    { id: null, label: 'All sources' },
    ...sources.map((source) => ({ id: source.source, label: source.label })),
  ]
  return (
    <div role="group" aria-labelledby={labelId} className={styles.filters}>
      <span id={labelId} className="sr-only">
        Source
      </span>
      {options.map((option) => (
        <button
          key={option.id ?? 'all'}
          type="button"
          aria-pressed={option.id === chosen}
          className={styles.filter}
          onClick={() => onChoose(option.id)}
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}

export function NewsScreen() {
  const [params, setParams] = useSearchParams()
  const source = (params.get('source') || null) as NewsSource | null
  const isin = params.get('isin') || null
  const news = useNews({ source, isin }, { keepPrevious: true })
  const nameId = useId()
  const access = usePortfolioAccess()
  const first = news.data?.pages[0]

  function choose(key: 'source' | 'isin', value: string | null) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    setParams(next, { replace: true })
  }

  const items = news.data?.pages.flatMap((page) => page.items) ?? []
  const chosenName = first?.followed.find((name) => name.isin === isin)
  return (
    <Page>
      <PageHeader
        title="News"
        description={`The last ${NEWS_DAYS} days from Upstox for the stocks you hold, the fund picks and the names on your watchlist or in research, and from the official SEBI, RBI and PIB feeds. Headlines, summaries and links as each source sent them; AlphaPulse never fetches the articles.`}
      />
      {news.isPending && <LoadingSkeleton shapes={['list']}>Loading the news.</LoadingSkeleton>}
      {news.isError && (
        <p role="alert" className={styles.error}>
          {news.error.message}
        </p>
      )}
      {/* The names followed and their news say what he holds. */}
      {access === 'unread' && <AccessUnread />}
      {first && access !== 'unread' && (
        <Card title="Feed" description={`${first.total} ${first.total === 1 ? 'item' : 'items'}, newest first.`}>
          <div className={styles.controls}>
            <SourceFilter sources={first.sources} chosen={source} onChoose={(value) => choose('source', value)} />
            <div className={styles.field}>
              <label htmlFor={nameId} className={styles.label}>
                Name
              </label>
              <NativeSelect
                id={nameId}
                className={styles.select}
                value={isin ?? ALL}
                onChange={(event) => choose('isin', event.target.value || null)}
              >
                <option value={ALL}>All names and feeds</option>
                {isin && !chosenName && <option value={isin}>{isin}</option>}
                {first.followed.map((name) => (
                  <option key={name.isin} value={name.isin}>
                    {followedText(name)}
                  </option>
                ))}
              </NativeSelect>
            </div>
          </div>
          {first.followed.length === 0 && (
            <p className={styles.hint}>
              No name is held, on the watchlist or in research, so Upstox is asked for nothing. Holdings arrive with the
              daily Groww sync, and you can add a name on the Watchlist or Candidates screen.
            </p>
          )}
          {items.length === 0 ? (
            <EmptyState icon={Newspaper} title={`No news in the last ${NEWS_DAYS} days`} compact>
              {isin
                ? 'Upstox has sent nothing for this name. It sends each name’s latest few items.'
                : source
                  ? 'This source has sent nothing in that time.'
                  : 'The news jobs have stored nothing yet. The System tab under Settings shows their runs.'}
            </EmptyState>
          ) : (
            <NewsList items={items} sources={first.sources} />
          )}
          {news.hasNextPage && (
            <div className={styles.more}>
              <Button variant="secondary" onClick={() => void news.fetchNextPage()} disabled={news.isFetchingNextPage}>
                {news.isFetchingNextPage ? 'Loading' : 'Show older items'}
              </Button>
            </div>
          )}
        </Card>
      )}
    </Page>
  )
}
