import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import { FakeEventSource } from './eventSource'

// jsdom has no modal dialog support, so the Sheet component's showModal and close are stubbed.
HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
  this.setAttribute('open', '')
}
HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
  this.removeAttribute('open')
  this.dispatchEvent(new Event('close'))
}

// No test reaches a real network. A test that needs the API stubs fetch itself, and one that
// needs the live stream drives FakeEventSource.
beforeEach(() => {
  vi.stubGlobal('fetch', () => Promise.reject(new TypeError('network disabled in tests')))
  FakeEventSource.opened = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  localStorage.clear()
  document.documentElement.setAttribute('data-theme', 'dark')
})
