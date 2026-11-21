import { ExternalLink } from 'lucide-react'
import { Link } from 'react-router'
import type { NewsItem, NewsSource, NewsSourceInfo } from '../api/news'
import { formatIstDateTime } from '../lib/format'
import styles from './NewsList.module.css'

interface NewsListProps {
  items: readonly NewsItem[]
  sources: readonly NewsSourceInfo[]
  /** Leave out the names, as the Dossier does for its own company. */
  hideNames?: boolean
  /** Headings only, as the Today screen shows them. */
  hideSummaries?: boolean
}

function sourceLabel(sources: readonly NewsSourceInfo[], source: NewsSource): string {
  return sources.find((item) => item.source === source)?.label ?? source
}

/** Each item as its source sent it: heading, summary and a link out. AlphaPulse never fetches the article. */
export function NewsList({ items, sources, hideNames = false, hideSummaries = false }: NewsListProps) {
  return (
    <ol className={styles.items} aria-label="News items">
      {items.map((item) => (
        <li key={item.id} className={styles.item}>
          <article className={styles.article} aria-labelledby={`news-${item.id}`}>
            <p className={styles.meta}>
              <span className={styles.source}>{sourceLabel(sources, item.source)}</span>
              <span aria-hidden> · </span>
              {item.published_sent ? (
                <time dateTime={item.published_at}>{formatIstDateTime(item.published_at)}</time>
              ) : (
                <span>
                  First seen <time dateTime={item.published_at}>{formatIstDateTime(item.published_at)}</time>; the
                  feed sends no time
                </span>
              )}
            </p>
            <h3 id={`news-${item.id}`} className={styles.heading}>
              <a className={styles.link} href={item.link} target="_blank" rel="noopener noreferrer">
                {item.heading}
                <ExternalLink size={14} aria-hidden className={styles.icon} />
                <span className="sr-only"> (opens the source's page)</span>
              </a>
            </h3>
            {!hideSummaries && item.summary && <p className={styles.summary}>{item.summary}</p>}
            {!hideNames && item.names.length > 0 && (
              <ul className={styles.names} aria-label="Names">
                {item.names.map((name) => (
                  <li key={name.isin}>
                    <Link className={styles.name} to={`/dossier/${name.isin}`}>
                      {name.symbol ?? name.name}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </article>
        </li>
      ))}
    </ol>
  )
}
