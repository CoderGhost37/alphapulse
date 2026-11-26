import { describe, expect, it } from 'vitest'
import screen from './OverviewScreen.tsx?raw'

describe('the Overview screen', () => {
  it('writes no sentence of its own: every word comes from overviewSentences.ts', () => {
    const inline = [
      ...screen.matchAll(/\b(?:title|description|label|name|aria-label)="[A-Z][^"]*"/g),
      ...screen.matchAll(/>\s*[A-Z][a-z]+[^<>{}]*</g),
      ...screen.matchAll(/'[A-Z][a-z]+ [^']*'/g),
      ...screen.matchAll(/`[A-Z][a-z]+ [^`]*`/g),
    ].map((match) => match[0])
    expect(inline).toEqual([])
  })
})
