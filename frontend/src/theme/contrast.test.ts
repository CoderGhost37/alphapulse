// @vitest-environment node
/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// vitest runs from frontend/, and the file is read as text because the test config skips CSS.
const css = readFileSync(resolve(process.cwd(), '../docs/brand/tokens.css'), 'utf8')

function tokens(selector: string): Record<string, string> {
  const start = css.indexOf(selector)
  const body = css.slice(css.indexOf('{', start) + 1, css.indexOf('\n}', start))
  return Object.fromEntries(
    [...body.matchAll(/--ap-([a-z0-9-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1]!, m[2]!]),
  )
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi! + 0.05) / (lo! + 0.05)
}

const themes = {
  dark: tokens('[data-theme="dark"] {'),
  light: tokens('[data-theme="light"] {'),
}

// Every foreground and background pair the shell and components actually use.
const TEXT_PAIRS: [string, string][] = [
  ['text', 'bg'],
  ['text', 'surface'],
  ['text', 'elevated'],
  ['text-secondary', 'bg'],
  ['text-secondary', 'surface'],
  ['text-secondary', 'elevated'],
  ['text-muted', 'bg'],
  ['text-muted', 'surface'],
  ['text-muted', 'elevated'],
  ['brand-text', 'bg'],
  ['brand-text', 'surface'],
  ['brand-text', 'brand-subtle'],
  ['brand-on', 'brand'],
  ['gain', 'surface'],
  ['gain', 'bg'],
  ['gain', 'gain-subtle'],
  ['loss', 'surface'],
  ['loss', 'bg'],
  ['loss', 'loss-subtle'],
  ['warning', 'surface'],
  ['warning', 'warning-subtle'],
  ['info', 'surface'],
]

describe.each(Object.entries(themes))('%s theme contrast', (_name, t) => {
  it.each(TEXT_PAIRS)('%s on %s meets AA for text (4.5:1)', (fg, bg) => {
    expect(contrast(t[fg]!, t[bg]!)).toBeGreaterThanOrEqual(4.5)
  })

  it.each(['bg', 'surface'])('the focus ring is visible on %s (3:1)', (bg) => {
    expect(contrast(t['focus-ring']!, t[bg]!)).toBeGreaterThanOrEqual(3)
  })
})
