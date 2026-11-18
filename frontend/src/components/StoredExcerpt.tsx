import { Fragment } from 'react'
import styles from './StoredExcerpt.module.css'

/** PDFium's mark where it joined a word hyphenated across a line end. */
export const LINE_END_HYPHEN = '\u0002'

/**
 * Stored page text for display only. CRLF shows as a line break and each U+0002 as an underlined
 * hyphen, and the text itself is never changed.
 */
export function StoredText({ text }: { text: string }) {
  return text
    .replace(/\r\n?/g, '\n')
    .split(LINE_END_HYPHEN)
    .map((part, index) => (
      <Fragment key={index}>
        {index > 0 && (
          <span className={styles.mark} title="Line-end hyphen joined by PDFium (U+0002 in the stored text)">
            -
          </span>
        )}
        {part}
      </Fragment>
    ))
}

export interface Excerpt {
  before: string
  match: string
  after: string
}

/** A match in stored page text, highlighted, with the text around it. */
export function StoredExcerpt({ label, excerpt }: { label: string; excerpt: Excerpt }) {
  return (
    <figure className={styles.figure}>
      <figcaption className={styles.caption}>{label}</figcaption>
      <pre className={styles.excerpt} aria-label="Stored excerpt">
        <StoredText text={excerpt.before} />
        <mark className={styles.match}>
          <StoredText text={excerpt.match} />
        </mark>
        <StoredText text={excerpt.after} />
      </pre>
    </figure>
  )
}
