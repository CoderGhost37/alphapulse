import { FileText } from 'lucide-react'
import { Fragment, useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import {
  documentFileUrl,
  useAddDocument,
  useCorrectDetails,
  useDocument,
  useDocuments,
  usePageText,
  useQuoteCheck,
  type Added,
  type DocumentDetails,
  type QuoteCheck,
  type QuoteExcerpt,
  type QuoteResult,
  type SourceDocument,
} from '../api/documents'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './SourcesScreen.module.css'

/** PDFium's mark where it joined a word hyphenated across a line end. */
const LINE_END_HYPHEN = '\u0002'
// Anything but spaces, line breaks and control characters.
const VISIBLE = /[^\s\p{Cc}]/u

function positive(value: string | null): number | null {
  if (value === null || !/^[1-9]\d*$/.test(value)) return null
  return Number(value)
}

function published(day: string | null): string {
  return day === null ? 'Publication date not supplied' : formatIstDate(day)
}

function bytes(size: number): string {
  return `${formatQuantity(String(size))} bytes`
}

function addedText({ outcome, document }: Added): string {
  const pages = `${document.parse.page_count} ${document.parse.page_count === 1 ? 'page' : 'pages'}`
  switch (outcome) {
    case 'added':
      return `Added “${document.title}”: ${pages}, ${document.parse.pages_without_text} without text.`
    case 'already_in_library':
      return `This file is already in the library as “${document.title}”. Nothing was added, and the details you entered were not used.`
    default: {
      const unknown: never = outcome
      return unknown
    }
  }
}

export function SourcesScreen() {
  const [params, setParams] = useSearchParams()
  const documentId = positive(params.get('document'))
  const page = positive(params.get('page')) ?? 1

  function open(id: number) {
    setParams({ document: String(id), page: '1' })
  }

  return (
    <Page>
      <PageHeader
        title="Sources"
        description="Reports and official documents you upload, with the text from each physical PDF page. Read the page text and download the unchanged file."
      />
      <AddDocument onAdded={open} />
      <Library selectedId={documentId} onOpen={open} />
      {documentId !== null && (
        <DocumentView
          key={documentId}
          documentId={documentId}
          page={page}
          onPage={(number) => setParams({ document: String(documentId), page: String(number) }, { replace: true })}
        />
      )}
    </Page>
  )
}

function AddDocument({ onAdded }: { onAdded: (documentId: number) => void }) {
  const add = useAddDocument()
  const form = useRef<HTMLFormElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [publisher, setPublisher] = useState('')
  const [title, setTitle] = useState('')
  const [publishedOn, setPublishedOn] = useState('')
  const ready = file !== null && publisher.trim() !== '' && title.trim() !== ''

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file === null || !ready) return
    add.mutate(
      { file, details: { publisher, title, published_on: publishedOn || null } },
      {
        onSuccess: (added) => {
          form.current?.reset()
          setFile(null)
          setPublisher('')
          setTitle('')
          setPublishedOn('')
          onAdded(added.document.id)
        },
      },
    )
  }

  return (
    <Card title="Add a PDF" description="Saved as uploaded. No AI service receives the file.">
      <p className={styles.explain}>
        AlphaPulse reads text within the visible area of each PDF page. It runs no OCR, so text inside images is
        not read. Files may be up to 16 MiB and 300 pages. The same file uploaded again, under any name, is the
        document already in the library.
      </p>
      <form ref={form} className={styles.form} onSubmit={submit}>
        <label className={styles.field}>
          <span>PDF file</span>
          <input type="file" accept=".pdf,application/pdf" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <label className={styles.field}>
          <span>Publisher</span>
          <input type="text" maxLength={200} value={publisher} onChange={(event) => setPublisher(event.target.value)} />
        </label>
        <label className={`${styles.field} ${styles.wide}`}>
          <span>Title</span>
          <input type="text" maxLength={300} value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>
        <DateField value={publishedOn} onChange={setPublishedOn} />
        <Button type="submit" variant="primary" disabled={!ready || add.isPending}>
          {add.isPending ? 'Reading the PDF…' : 'Add to library'}
        </Button>
      </form>
      {add.isError && (
        <p role="alert" className={styles.error}>
          {add.error.message}
        </p>
      )}
      {add.data && (
        <p role="status" className={add.data.outcome === 'added' ? styles.saved : styles.explain}>
          {addedText(add.data)}
        </p>
      )}
    </Card>
  )
}

function DateField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const id = useId()
  return (
    <div className={styles.field}>
      <label htmlFor={id}>Publication date (optional)</label>
      <input
        id={id}
        type="date"
        value={value}
        aria-describedby={`${id}-hint`}
        onChange={(event) => onChange(event.target.value)}
      />
      <span id={`${id}-hint`} className={styles.hint}>
        Only a day the document itself gives. Leave it empty for a month or no date.
      </span>
    </div>
  )
}

function Library({ selectedId, onOpen }: { selectedId: number | null; onOpen: (documentId: number) => void }) {
  const library = useDocuments()
  const documents = library.data?.pages.flatMap((page) => page.documents) ?? []
  const columns: readonly Column<SourceDocument>[] = [
    { id: 'title', header: 'Title', cell: (document) => <span className={styles.title}>{document.title}</span> },
    { id: 'publisher', header: 'Publisher', cell: (document) => <span className={styles.publisher}>{document.publisher}</span> },
    {
      id: 'published',
      header: 'Published',
      cell: (document) => (document.published_on === null ? <span className={styles.muted}>Not supplied</span> : formatIstDate(document.published_on)),
    },
    { id: 'pages', header: 'Pages', numeric: true, cell: (document) => document.parse.page_count },
    { id: 'added', header: 'Added', cell: (document) => <span className={styles.addedAt}>{formatIstDateTime(document.uploaded_at)}</span> },
    { id: 'file', header: 'File', cell: (document) => <span className={`${styles.codes} ${styles.fileName}`}>{document.file.name}</span> },
    {
      id: 'open',
      header: 'Open',
      cell: (document) => (
        <Button aria-pressed={document.id === selectedId} onClick={() => onOpen(document.id)}>
          Open <span className="sr-only">{document.title}</span>
        </Button>
      ),
    },
  ]

  return (
    <Card title="Library" description="Newest upload first.">
      {library.isPending && <p role="status">Loading the library.</p>}
      {library.isError && <p role="alert">{library.error.message}</p>}
      {library.data && (
        <DataTable
          caption="Documents in the library"
          columns={columns}
          rows={documents}
          rowKey={(document) => String(document.id)}
          empty={
            <EmptyState icon={FileText} title="No documents yet" compact>
              <p>Add a PDF above. It appears here with its pages.</p>
            </EmptyState>
          }
        />
      )}
      {library.hasNextPage && (
        <Button disabled={library.isFetchingNextPage} onClick={() => void library.fetchNextPage()}>
          {library.isFetchingNextPage ? 'Loading…' : 'Show older documents'}
        </Button>
      )}
    </Card>
  )
}

interface DocumentViewProps {
  documentId: number
  page: number
  onPage: (number: number) => void
}

function DocumentView({ documentId, page, onPage }: DocumentViewProps) {
  const found = useDocument(documentId)
  if (found.isPending) {
    return (
      <Card title="Document">
        <p role="status">Loading the document.</p>
      </Card>
    )
  }
  if (found.isError) {
    return (
      <Card title="Document">
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
      </Card>
    )
  }
  return <DocumentDetail document={found.data} page={page} onPage={onPage} />
}

function sameDetails(document: SourceDocument, other: SourceDocument): boolean {
  return (
    document.publisher === other.publisher &&
    document.title === other.title &&
    document.published_on === other.published_on
  )
}

function DocumentDetail({ document, page, onPage }: { document: SourceDocument; page: number; onPage: (number: number) => void }) {
  const correct = useCorrectDetails(document.id)
  const [correcting, setCorrecting] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const pageCount = document.parse.page_count
  const shown = Math.min(page, pageCount)

  useEffect(() => {
    if (shown !== page) onPage(shown)
  }, [shown, page, onPage])

  return (
    <Card
      title={document.title}
      description={`${document.publisher} · ${published(document.published_on)}`}
      actions={
        !correcting && (
          <Button
            onClick={() => {
              correct.reset()
              setNote(null)
              setCorrecting(true)
            }}
          >
            Correct details <span className="sr-only">{`of ${document.title}`}</span>
          </Button>
        )
      }
    >
      {correcting ? (
        <CorrectDetails
          document={document}
          saving={correct.isPending}
          error={correct.isError ? correct.error.message : null}
          onSave={(details) =>
            correct.mutate(details, {
              onSuccess: (saved) => {
                setNote(
                  sameDetails(document, saved)
                    ? 'Nothing changed.'
                    : 'Details saved. The file, its pages and its parse did not change.',
                )
                setCorrecting(false)
              },
            })
          }
          onCancel={() => setCorrecting(false)}
        />
      ) : (
        note && (
          <p role="status" className={styles.saved}>
            {note}
          </p>
        )
      )}
      <dl className={styles.details} aria-label="Document details">
        <Detail term="Publisher">{document.publisher}</Detail>
        <Detail term="Published">{published(document.published_on)}</Detail>
        <Detail term="Added">{formatIstDateTime(document.uploaded_at)}</Detail>
        <Detail term="Pages">
          {pageCount}, {document.parse.pages_without_text} without text
        </Detail>
        <Detail term="File" wide>
          <a href={documentFileUrl(document.id)}>Download as uploaded (unchanged file)</a>{' '}
          <span className={styles.codes}>
            {document.file.name} · {bytes(document.file.size_bytes)}
          </span>
        </Detail>
        <Detail term="SHA-256" wide>
          <span className={styles.hash}>{document.file.sha256}</span>
        </Detail>
        <Detail term="Read by" wide>
          <span className={styles.codes}>{document.parse.parser}</span>
          <span className={styles.hint}>
            Parse #{document.parse.id}, {formatIstDateTime(document.parse.parsed_at)}
          </span>
        </Detail>
      </dl>
      <PageView document={document} page={shown} onPage={onPage} />
    </Card>
  )
}

function Detail({ term, wide = false, children }: { term: string; wide?: boolean; children: ReactNode }) {
  return (
    <div className={wide ? styles.wide : undefined}>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  )
}

interface CorrectDetailsProps {
  document: SourceDocument
  saving: boolean
  error: string | null
  onSave: (details: DocumentDetails) => void
  onCancel: () => void
}

function CorrectDetails({ document, saving, error, onSave, onCancel }: CorrectDetailsProps) {
  const [publisher, setPublisher] = useState(document.publisher)
  const [title, setTitle] = useState(document.title)
  const [publishedOn, setPublishedOn] = useState(document.published_on ?? '')
  const ready = publisher.trim() !== '' && title.trim() !== ''

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (ready) onSave({ publisher, title, published_on: publishedOn || null })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Correct details">
      <label className={styles.field}>
        <span>Publisher</span>
        <input type="text" maxLength={200} value={publisher} onChange={(event) => setPublisher(event.target.value)} />
      </label>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Title</span>
        <input type="text" maxLength={300} value={title} onChange={(event) => setTitle(event.target.value)} />
      </label>
      <DateField value={publishedOn} onChange={setPublishedOn} />
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || saving}>
          {saving ? 'Saving…' : 'Save details'}
        </Button>
        <Button onClick={onCancel} disabled={saving}>
          Cancel
        </Button>
      </div>
      <p className={styles.hint}>
        Only these three details change. The file, its hash, its parse and its page text stay as they are, and the
        audit log keeps what each correction replaced.
      </p>
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </form>
  )
}

function PageView({ document, page, onPage }: { document: SourceDocument; page: number; onPage: (number: number) => void }) {
  const pageCount = document.parse.page_count
  const text = usePageText(document.parse.id, page)
  const selectId = useId()
  const numbers = Array.from({ length: pageCount }, (_, index) => index + 1)

  return (
    <section className={styles.pageView} aria-labelledby={`${selectId}-heading`}>
      <div className={styles.pageBar}>
        <h3 id={`${selectId}-heading`} className={styles.subheading}>
          PDF page {page} of {pageCount}
        </h3>
        <div className={styles.actions}>
          <Button disabled={page <= 1} onClick={() => onPage(page - 1)}>
            Previous page
          </Button>
          <label className={styles.inline} htmlFor={selectId}>
            <span className="sr-only">Go to PDF page</span>
            <select id={selectId} value={page} onChange={(event) => onPage(Number(event.target.value))}>
              {numbers.map((number) => (
                <option key={number} value={number}>
                  Page {number}
                </option>
              ))}
            </select>
          </label>
          <Button disabled={page >= pageCount} onClick={() => onPage(page + 1)}>
            Next page
          </Button>
        </div>
      </div>
      <p className={styles.hint}>
        The page&apos;s position in the file, counted from 1. A number printed on the page can differ.
      </p>
      <p className={styles.hint}>
        Text can lose table columns or characters. Use the unchanged PDF to check them.
      </p>
      <CheckQuote document={document} page={page} />
      {text.isPending && <p role="status">Loading PDF page {page}.</p>}
      {text.isError && (
        <p role="alert" className={styles.error}>
          {text.error.message}
        </p>
      )}
      {text.data &&
        (text.data.document_id !== document.id || text.data.parse_id !== document.parse.id ? (
          <p role="alert" className={styles.error}>
            This page belongs to another document, so it is not shown.
          </p>
        ) : (
          <PageBody text={text.data.text} />
        ))}
    </section>
  )
}

function PageBody({ text }: { text: string }) {
  if (!VISIBLE.test(text)) {
    return (
      <EmptyState icon={FileText} title="No text on this page" compact>
        <p>
          PDFium found no characters inside this page&apos;s visible area. The page may be blank, show only images, or
          hold text PDFium cannot read. AlphaPulse runs no OCR, so check the downloaded PDF to see what the page shows.
        </p>
      </EmptyState>
    )
  }
  return (
    <>
      <pre className={styles.text} aria-label="Page text">
        <StoredText text={text} />
      </pre>
      {text.includes(LINE_END_HYPHEN) && (
        <p className={styles.hint}>
          An underlined <span className={styles.mark}>-</span> is where PDFium joined a word hyphenated across a line
          end. The stored text has U+0002 there, and nothing else is changed.
        </p>
      )}
    </>
  )
}

/**
 * Stored page text for display only. CRLF shows as a line break and each U+0002 as an underlined
 * hyphen, and the text itself is never changed.
 */
function StoredText({ text }: { text: string }) {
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

function CheckQuote({ document, page }: { document: SourceDocument; page: number }) {
  const check = useQuoteCheck()
  const [draft, setDraft] = useState('')
  const id = useId()
  const sent = check.variables
  // A check's answer or error shows only beside the page and exact text it was sent for, so an
  // edit, another page or a late reply never shows an answer for something else.
  const current =
    sent !== undefined &&
    sent.documentId === document.id &&
    sent.parseId === document.parse.id &&
    sent.number === page &&
    sent.quote === draft
  const pending = current && check.isPending

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (draft.trim() === '' || pending) return
    check.mutate({ documentId: document.id, parseId: document.parse.id, number: page, quote: draft })
  }

  return (
    <form className={styles.quoteForm} onSubmit={submit} aria-label="Check a quote">
      <label className={`${styles.field} ${styles.quoteField}`}>
        <span>Quote to check on PDF page {page}</span>
        <textarea
          rows={3}
          value={draft}
          aria-describedby={`${id}-hint`}
          onChange={(event) => setDraft(event.target.value)}
        />
      </label>
      <p id={`${id}-hint`} className={styles.hint}>
        Looks for the text on this stored page only, as whole words and numbers. Nothing you type is saved.
      </p>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={draft.trim() === '' || pending}>
          {pending ? 'Checking…' : 'Check'}
        </Button>
      </div>
      {pending && <p role="status">Checking PDF page {page}.</p>}
      {current && check.isError && (
        <p role="alert" className={styles.error}>
          {check.error.message}
        </p>
      )}
      {current && check.data && <QuoteAnswer answer={check.data} />}
    </form>
  )
}

function headline(result: QuoteResult): string {
  switch (result.status) {
    case 'found':
      return 'Found on this PDF page'
    case 'not_verified':
      return 'Could not verify on this PDF page'
    default: {
      const unknown: never = result
      return unknown
    }
  }
}

/** What the excerpt shows, or null for an answer that has none. */
function excerptLabel(result: QuoteResult): string | null {
  switch (result.status) {
    case 'found':
      return 'Stored text, with what comes before and after it'
    case 'not_verified':
      switch (result.reason) {
        case 'partial':
          return 'Found only inside a longer word or number'
        case 'empty':
        case 'too_long':
        case 'not_found':
        case 'too_many_partials':
        case 'unsupported_format':
          return null
        default: {
          const unknown: never = result.reason
          return unknown
        }
      }
    default: {
      const unknown: never = result
      return unknown
    }
  }
}

function QuoteAnswer({ answer }: { answer: QuoteCheck }) {
  const { result } = answer
  const label = excerptLabel(result)
  return (
    <div role="status" className={styles.answer}>
      <p className={styles.answerHeading}>{headline(result)}</p>
      <p>{result.message}</p>
      {label !== null && result.excerpt !== null && <Excerpt label={label} excerpt={result.excerpt} />}
      <p className={styles.hint}>
        Checked with {answer.policy} against parse #{answer.parse_id}, PDF page {answer.number}. A match shows the
        text is on this stored page. It does not show what the text means, which year or column a number belongs to,
        or that a claim built on it is right.
      </p>
    </div>
  )
}

function Excerpt({ label, excerpt }: { label: string; excerpt: QuoteExcerpt }) {
  return (
    <figure className={styles.excerptFigure}>
      <figcaption className={styles.hint}>{label}</figcaption>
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
