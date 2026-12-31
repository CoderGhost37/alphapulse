import { type Feed, type FeedHealth, type SegmentStatus, useFeed } from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { type Status, StatusBadge } from '../components/StatusBadge'
import { formatIstDateTime, formatIstTime, formatQuantity } from '../lib/format'
import styles from './FeedCard.module.css'
import cards from './SystemCards.module.css'

const HEALTH: Record<FeedHealth, { status: Status; label: string }> = {
  live: { status: 'ok', label: 'Live' },
  idle: { status: 'ok', label: 'Idle' },
  connecting: { status: 'warning', label: 'Connecting' },
  backoff: { status: 'warning', label: 'Reconnecting' },
  halted: { status: 'error', label: 'Halted' },
  not_running: { status: 'error', label: 'Not running' },
  redis_unreachable: { status: 'error', label: 'Redis unreachable' },
}

const NSE: Record<SegmentStatus, string> = {
  PRE_OPEN_START: 'Pre-open',
  PRE_OPEN_END: 'Pre-open ended',
  NORMAL_OPEN: 'Open',
  NORMAL_CLOSE: 'Closed',
  CLOSING_START: 'Closing session',
  CLOSING_END: 'Closing session ended',
}

function count(value: number): string {
  return formatQuantity(String(value))
}

function feedHeadline(feed: Feed): string {
  switch (feed.health) {
    case 'live':
      return `Live since ${formatIstTime(feed.status?.since)}.`
    case 'idle':
      return `Outside market hours. Connects at ${formatIstDateTime(feed.next_at)}.`
    case 'connecting':
      return 'Connecting to Upstox.'
    case 'backoff':
      return `Dropped: ${feed.detail}. Tries again at ${formatIstTime(feed.next_at)}.`
    case 'halted':
      return `Stopped: ${feed.detail}. Reads the login file again at ${formatIstTime(feed.next_at)}.`
    case 'not_running':
      return 'The feed process is not running: it has written no status for 20 seconds.'
    case 'redis_unreachable':
      return 'The API cannot reach Redis, so the feed’s state is unknown.'
  }
}

function Figures({ status }: { status: NonNullable<Feed['status']> }) {
  const subscribed = status.indices + status.held + status.watched + status.today
  return (
    <dl className={styles.figures}>
      <div>
        <dt>Subscribed</dt>
        <dd className="tabular">{count(subscribed)}</dd>
        <dd className={cards.muted}>
          {count(status.indices)} indices, {count(status.held)} held, {count(status.watched)} watched, {count(status.today)} more on Today
        </dd>
      </div>
      <div>
        <dt>Quotes in the last minute</dt>
        <dd className="tabular">{count(status.quotes_last_minute)}</dd>
      </div>
      <div>
        <dt>Last frame</dt>
        <dd>{formatIstTime(status.last_frame_at)}</dd>
      </div>
      <div>
        <dt>NSE per Upstox</dt>
        <dd>{status.nse ? NSE[status.nse] : '–'}</dd>
      </div>
      <div>
        <dt>Reconnects</dt>
        <dd className="tabular">{count(status.reconnects)}</dd>
      </div>
    </dl>
  )
}

/** The feed process: its phase, what it follows, and how fresh its quotes are. */
export function FeedCard() {
  const feed = useFeed()
  const health = feed.data ? HEALTH[feed.data.health] : null
  return (
    <Card
      title="Live feed"
      description="One Upstox market data socket for the market strip's indices and the held and watched names and the stocks on Today, from 09:00 to 16:05 IST on trading days. Each name's latest quote is kept in Redis."
    >
      {feed.isPending && <LoadingSkeleton shapes={['summary']}>Loading the feed status.</LoadingSkeleton>}
      {feed.isError && (
        <p role="alert" className={cards.alert}>
          {feed.error.message}
        </p>
      )}
      {feed.data && health && (
        <div className={styles.body}>
          <div className={styles.head}>
            <StatusBadge status={health.status} label={health.label} />
            <p className={health.status === 'error' ? cards.alert : cards.note}>{feedHeadline(feed.data)}</p>
          </div>
          {feed.data.status && <Figures status={feed.data.status} />}
          {feed.data.status && feed.data.status.left_out > 0 && (
            <p className={cards.warning}>
              {count(feed.data.status.left_out)} names are over the cap of 50 each for held, watched and Today, and are not followed.
            </p>
          )}
        </div>
      )}
    </Card>
  )
}
