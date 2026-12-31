import type { Feed, LiveEvent } from '../api/live'

/** The feed's state as the stream sends it, last heard from at `lastFrameAt`. */
export function feed(health: Feed['health'], lastFrameAt: string | null = '2026-11-23T11:02:13+05:30'): Feed {
  return {
    health,
    detail: null,
    next_at: null,
    status: {
      since: '2026-11-23T09:00:00+05:30',
      written_at: '2026-11-23T11:02:15+05:30',
      indices: 6,
      held: 12,
      watched: 30,
      today: 8,
      left_out: 0,
      nse: null,
      last_frame_at: lastFrameAt,
      quotes_last_minute: 0,
      reconnects: 1,
    },
  }
}

/** Stands in for the browser's EventSource. A test drives the newest one through `latest()`. */
export class FakeEventSource {
  static opened: FakeEventSource[] = []

  readonly url: string
  closed = false
  onmessage: ((message: MessageEvent<string>) => void) | null = null
  onerror: ((event: Event) => void) | null = null

  constructor(url: string) {
    this.url = url
    FakeEventSource.opened.push(this)
  }

  close() {
    this.closed = true
  }

  send(event: LiveEvent) {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(event) }))
  }

  fail() {
    this.onerror?.(new Event('error'))
  }

  static open(): FakeEventSource[] {
    return FakeEventSource.opened.filter((source) => !source.closed)
  }

  static latest(): FakeEventSource {
    const source = FakeEventSource.opened.at(-1)
    if (!source) throw new Error('no EventSource was opened')
    return source
  }
}
