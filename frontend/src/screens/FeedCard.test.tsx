import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createQueryClient } from '../api/queryClient'
import type { Feed } from '../api/system'
import { FeedCard } from './FeedCard'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
}

const STATUS: NonNullable<Feed['status']> = {
  since: '2026-11-23T09:00:02+05:30',
  written_at: '2026-11-23T10:00:00+05:30',
  indices: 6,
  held: 12,
  watched: 30,
  today: 8,
  left_out: 0,
  nse: 'NORMAL_OPEN',
  last_frame_at: '2026-11-23T09:59:59+05:30',
  quotes_last_minute: 4210,
  reconnects: 1,
}

function show(feed: Feed | Response) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      expect(`${request.method} ${new URL(request.url).pathname}`).toBe('GET /api/feed')
      return feed instanceof Response ? feed : json(feed)
    }),
  )
  render(
    <QueryClientProvider client={createQueryClient()}>
      <FeedCard />
    </QueryClientProvider>,
  )
}

describe('FeedCard', () => {
  it('shows a live feed with what it follows and how fresh it is', async () => {
    show({ health: 'live', detail: null, next_at: null, status: STATUS })

    expect(await screen.findByText('Live since 09:00:02 IST.')).toBeInTheDocument()
    expect(screen.getByText('Live')).toBeInTheDocument()
    expect(screen.getByText('56')).toBeInTheDocument()
    expect(screen.getByText('6 indices, 12 held, 30 watched, 8 more on Today')).toBeInTheDocument()
    expect(screen.getByText('4,210')).toBeInTheDocument()
    expect(screen.getByText('09:59:59 IST')).toBeInTheDocument()
    expect(screen.getByText('Open')).toBeInTheDocument()
    expect(screen.queryByText(/over the cap/)).not.toBeInTheDocument()
  })

  it('reads a closed market as idle with the next connection time, not as an outage', async () => {
    show({
      health: 'idle',
      detail: null,
      next_at: '2026-11-23T09:00:00+05:30',
      status: { ...STATUS, nse: 'CLOSING_END', left_out: 3 },
    })

    expect(await screen.findByText('Outside market hours. Connects at 23 Nov 2026, 09:00 IST.')).toBeInTheDocument()
    expect(screen.getByText('Idle')).toBeInTheDocument()
    expect(screen.getByText(/3 held or watched names are over the cap/)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('says why a halted feed stopped and when it looks again', async () => {
    show({
      health: 'halted',
      detail: 'UPSTOX_ANALYTICS_TOKEN_FILE is not set',
      next_at: '2026-11-23T10:05:00+05:30',
      status: STATUS,
    })

    expect(
      await screen.findByText('Stopped: UPSTOX_ANALYTICS_TOKEN_FILE is not set. Reads the login file again at 10:05:00 IST.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Halted')).toBeInTheDocument()
  })

  it('tells a stopped feed process apart from an unreachable Redis', async () => {
    show({ health: 'not_running', detail: null, next_at: null, status: null })
    expect(await screen.findByText(/feed process is not running/)).toBeInTheDocument()
    expect(screen.queryByText('Subscribed')).not.toBeInTheDocument()
  })

  it('shows an error when the status cannot be read', async () => {
    show(json({ detail: 'boom' }, 500))
    expect(await screen.findByRole('alert')).toHaveTextContent('The feed status could not be loaded.')
  })
})
