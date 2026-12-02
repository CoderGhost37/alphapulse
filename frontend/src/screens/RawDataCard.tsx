import { Check, Copy, Download, FileText } from 'lucide-react'
import { useId, useState } from 'react'
import { rawContentUrl, SOURCE_LABELS } from '../api/macro'
import { type RawArtifact, type Source, useRawArtifacts, useRawText } from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Sheet } from '../components/Sheet'
import { formatBytes, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './SystemCards.module.css'

const SOURCES = Object.keys(SOURCE_LABELS) as Source[]
// A stored response can be megabytes; the sheet shows its start and links to the rest.
const SHOWN_CHARACTERS = 100_000
const TEXT_TYPES = /^(text\/|application\/(json|x-ndjson|xml|csv)\b|application\/[\w.+-]+\+(json|xml)\b)/i

function isText(artifact: RawArtifact): boolean {
  return TEXT_TYPES.test(artifact.content_type)
}

function CopyHash({ sha256 }: { sha256: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      className={styles.copy}
      aria-label={copied ? 'SHA-256 copied' : 'Copy SHA-256'}
      onClick={() => {
        void navigator.clipboard.writeText(sha256).then(() => setCopied(true))
      }}
    >
      {copied ? <Check size={12} aria-hidden /> : <Copy size={12} aria-hidden />}
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

export function RawDataCard() {
  const [source, setSource] = useState<Source | null>(null)
  const [open, setOpen] = useState<RawArtifact | null>(null)
  const artifacts = useRawArtifacts(source)
  const rows = artifacts.data?.pages.flatMap((page) => page.artifacts) ?? []
  const sourceId = useId()

  const columns: readonly Column<RawArtifact>[] = [
    {
      id: 'fetched',
      header: 'Fetched',
      cell: (artifact) => <span className={styles.nowrap}>{formatIstDateTime(artifact.fetched_at)}</span>,
    },
    { id: 'source', header: 'Source', cell: (artifact) => SOURCE_LABELS[artifact.source] },
    {
      id: 'name',
      header: 'Name',
      cell: (artifact) => (
        <button
          type="button"
          className={`${styles.linkButton} ${styles.truncate}`}
          title={artifact.name}
          onClick={() => setOpen(artifact)}
        >
          {artifact.name}
        </button>
      ),
    },
    {
      id: 'type',
      header: 'Type and size',
      cell: (artifact) => (
        <span className={styles.stack}>
          <span className={`${styles.mono} ${styles.truncate}`} title={artifact.content_type}>
            {artifact.content_type}
          </span>
          <span className={`${styles.muted} tabular`}>{formatBytes(artifact.size_bytes)}</span>
        </span>
      ),
    },
    {
      id: 'sha256',
      header: 'SHA-256',
      cell: (artifact) => (
        <span className={styles.hash} title={artifact.sha256}>
          {artifact.sha256.slice(0, 12)}…
          <CopyHash sha256={artifact.sha256} />
        </span>
      ),
    },
  ]

  return (
    <Card
      title="Raw data"
      description="Each downloaded file and API response as stored, newest first, with the hash of its bytes, so a figure traces back to its source. Text is shown with known secret shapes redacted."
    >
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={sourceId}>Source</label>
          <NativeSelect
            id={sourceId}
            value={source ?? ''}
            onChange={(event) => setSource(event.target.value === '' ? null : (event.target.value as Source))}
          >
            <option value="">All sources</option>
            {SOURCES.map((item) => (
              <option key={item} value={item}>
                {SOURCE_LABELS[item]}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {artifacts.isPending && <LoadingSkeleton shapes={['table']}>Loading the raw data.</LoadingSkeleton>}
      {artifacts.isError && (
        <p role="alert" className={styles.alert}>
          {artifacts.error.message}
        </p>
      )}
      {artifacts.data && (
        <DataTable
          caption="Stored files and responses"
          columns={columns}
          rows={rows}
          rowKey={(artifact) => String(artifact.id)}
          empty={
            <EmptyState compact icon={FileText} title="Nothing stored yet">
              <p>{source ? `No file from ${SOURCE_LABELS[source]} is stored.` : 'No job or upload has stored a file.'}</p>
            </EmptyState>
          }
        />
      )}
      {artifacts.hasNextPage && (
        <div className={styles.more}>
          <Button onClick={() => void artifacts.fetchNextPage()} disabled={artifacts.isFetchingNextPage}>
            {artifacts.isFetchingNextPage ? 'Loading…' : 'Show older files'}
          </Button>
          <span className={styles.muted}>{rows.length} shown</span>
        </div>
      )}
      <Sheet open={open !== null} onClose={() => setOpen(null)} title={open ? `Raw file #${open.id}` : 'Raw file'}>
        {open && <ArtifactDetail artifact={open} />}
      </Sheet>
    </Card>
  )
}

function ArtifactDetail({ artifact }: { artifact: RawArtifact }) {
  const textual = !artifact.exact_bytes && isText(artifact)
  const text = useRawText(textual ? artifact.id : null)

  return (
    <>
      <dl className={styles.details}>
        <div>
          <dt>Name</dt>
          <dd>{artifact.name}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{SOURCE_LABELS[artifact.source]}</dd>
        </div>
        <div>
          <dt>Fetched</dt>
          <dd>{formatIstDateTime(artifact.fetched_at)}</dd>
          <dd className={styles.muted}>When this content was first stored. The same bytes fetched again keep this time.</dd>
        </div>
        <div>
          <dt>Media type and size</dt>
          <dd>
            <span className={styles.mono}>{artifact.content_type}</span>, {formatBytes(artifact.size_bytes)}
          </dd>
        </div>
        <div>
          <dt>SHA-256 of the stored bytes</dt>
          <dd className={styles.fullHash}>{artifact.sha256}</dd>
          <dd>
            <CopyHash sha256={artifact.sha256} />
          </dd>
        </div>
      </dl>

      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Content</h3>
        {artifact.exact_bytes && (
          <>
            <p className={styles.note}>This file is sent as the exact bytes stored, unchanged, so its hash matches.</p>
            <a href={rawContentUrl(artifact.id)} download className={styles.more}>
              <Download size={14} aria-hidden />
              Download the stored file
            </a>
          </>
        )}
        {!artifact.exact_bytes && !textual && (
          <p className={styles.note}>
            A {artifact.content_type} file has no text view here, and only public workbooks are offered as downloads.
          </p>
        )}
        {textual && text.isPending && <LoadingSkeleton shapes={['text']}>Loading the text.</LoadingSkeleton>}
        {textual && text.isError && (
          <p role="alert" className={styles.alert}>
            {text.error.message}
          </p>
        )}
        {textual && text.data !== undefined && (
          <>
            <p className={styles.muted}>
              Known secret shapes are redacted, so this text can differ from the hashed bytes.
              {text.data.length > SHOWN_CHARACTERS &&
                ` Showing the first ${formatQuantity(String(SHOWN_CHARACTERS))} of ${formatQuantity(String(text.data.length))} characters.`}
            </p>
            <pre className={styles.text} aria-label="Stored text, redacted">
              {text.data.slice(0, SHOWN_CHARACTERS)}
            </pre>
            {text.data.length > SHOWN_CHARACTERS && (
              <a href={rawContentUrl(artifact.id)} target="_blank" rel="noreferrer">
                Open the whole text in a new tab
              </a>
            )}
          </>
        )}
      </div>
    </>
  )
}
