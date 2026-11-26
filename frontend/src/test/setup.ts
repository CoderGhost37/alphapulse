import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import { FakeEventSource } from './eventSource'

// A loaded host slows rendering, and the default one second fails a findBy while the screen
// is still on its way. A screen that never shows still fails.
configure({ asyncUtilTimeout: 10_000 })

// No test reaches a real network. A test that needs the API stubs fetch itself, and one that
// needs the live stream drives FakeEventSource.
beforeEach(() => {
  vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network disabled in tests')))
  FakeEventSource.opened = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

// A file marked `@vitest-environment node` has no DOM to clean.
const dom = typeof document !== 'undefined'

afterEach(() => {
  if (dom) cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  if (!dom) return
  localStorage.clear()
  document.documentElement.setAttribute('data-theme', 'light')
})
