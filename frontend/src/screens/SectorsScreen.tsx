import { Layers } from 'lucide-react'
import { useId, useMemo, useState, type FormEvent } from 'react'
import { rawContentUrl, SOURCE_LABELS } from '../api/macro'
import {
  useLatestPlacement,
  usePlacement,
  useUniverse,
  useUploadConstituents,
  type ImportRecord,
  type Member,
  type SectorBasis,
  type SectorSummary,
  type Universe,
} from '../api/universe'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatIstDate, formatIstDateTime } from '../lib/format'
import styles from './SectorsScreen.module.css'

const BASIS: Record<SectorBasis, { label: string; status?: Status }> = {
  industry: { label: 'NSE industry' },
  name_rule: { label: 'Needs review', status: 'warning' },
  manual: { label: 'Set by hand', status: 'ok' },
}

function matches(member: Member, words: string[]): boolean {
  const text = `${member.name} ${member.symbol ?? ''} ${member.isin}`.toLowerCase()
  return words.every((word) => text.includes(word))
}

export function SectorsScreen() {
  const universe = useUniverse()
  return (
    <Page>
      <PageHeader
        title="Sectors"
        description="The sector each Nifty 500 member is studied in, and why. Name rules split NSE's Financial Services into banks, NBFCs, insurance and capital markets, so each of those waits for you to confirm or change it. Sector scores come later."
      />
      {universe.isPending && <p role="status">Loading the Nifty 500.</p>}
      {universe.isError && <p role="alert">{universe.error.message}</p>}
      {universe.data && <Members universe={universe.data} />}
      <ConstituentUpload latest={universe.data?.latest_import ?? null} />
    </Page>
  )
}

function Members({ universe }: { universe: Universe }) {
  const [sector, setSector] = useState('all')
  const [reviewOnly, setReviewOnly] = useState(false)
  const [search, setSearch] = useState('')
  const sectorId = useId()
  const latest = useLatestPlacement()

  const names = useMemo(() => new Map(universe.sectors.map((item) => [item.code, item.name])), [universe.sectors])
  const rows = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean)
    return universe.members.filter(
      (member) =>
        (sector === 'all' || member.sector_code === sector) &&
        (!reviewOnly || member.basis === 'name_rule') &&
        matches(member, words),
    )
  }, [universe.members, sector, reviewOnly, search])

  const counts: Record<SectorBasis, number> = { industry: 0, name_rule: 0, manual: 0 }
  for (const member of universe.members) counts[member.basis] += 1

  const columns: readonly Column<Member>[] = [
    {
      id: 'company',
      header: 'Company',
      cell: (member) => (
        <span className={styles.company}>
          {member.name}
          <span className={styles.codes}>
            {member.symbol ?? '—'} · {member.isin}
          </span>
        </span>
      ),
    },
    { id: 'industry', header: 'NSE industry', cell: (member) => member.nse_industry },
    {
      id: 'sector',
      header: 'Sector',
      cell: (member) => <PlacementEditor member={member} sectors={universe.sectors} />,
    },
    {
      id: 'basis',
      header: 'Basis',
      cell: (member) => {
        const { label, status } = BASIS[member.basis]
        return status ? <StatusBadge status={status} label={label} /> : label
      },
    },
    { id: 'reason', header: 'Reason', cell: (member) => <span className={styles.reason}>{member.reason}</span> },
    { id: 'since', header: 'Member since', cell: (member) => formatIstDate(member.member_since) },
  ]

  if (universe.members.length === 0) {
    return (
      <Card title="Members">
        <EmptyState icon={Layers} title="No constituent file loaded yet">
          <p>Upload the Nifty 500 list below. Its members and their sectors appear here.</p>
        </EmptyState>
      </Card>
    )
  }

  return (
    <Card
      title="Members"
      description={
        universe.latest_import ? `${universe.index_code} as of ${formatIstDate(universe.latest_import.as_of)}.` : undefined
      }
    >
      <dl className={styles.counts}>
        <div>
          <dt>Members</dt>
          <dd className="tabular">{universe.members.length}</dd>
        </div>
        <div>
          <dt>Need review</dt>
          <dd className="tabular">{counts.name_rule}</dd>
        </div>
        <div>
          <dt>Set by hand</dt>
          <dd className="tabular">{counts.manual}</dd>
        </div>
        <div>
          <dt>Follow the NSE industry</dt>
          <dd className="tabular">{counts.industry}</dd>
        </div>
      </dl>
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={sectorId}>Sector</label>
          <select id={sectorId} value={sector} onChange={(event) => setSector(event.target.value)}>
            <option value="all">All sectors</option>
            {universe.sectors.map((item) => (
              <option key={item.code} value={item.code}>
                {item.name} ({item.members}
                {item.to_review > 0 ? `, ${item.to_review} to review` : ''})
              </option>
            ))}
          </select>
        </div>
        <label className={styles.field}>
          <span>Search</span>
          <input
            type="search"
            value={search}
            placeholder="Name, symbol or ISIN"
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <label className={styles.check}>
          <input type="checkbox" checked={reviewOnly} onChange={(event) => setReviewOnly(event.target.checked)} />
          Needs review only
        </label>
        <p className={styles.shown} aria-live="polite">
          {rows.length} of {universe.members.length} members
        </p>
      </div>
      <p role="status" className={styles.saved}>
        {latest &&
          `${latest.kind === 'confirm' ? 'Confirmed' : 'Moved'} ${latest.member.name} ${latest.kind === 'confirm' ? 'in' : 'to'} ${names.get(latest.sectorCode) ?? latest.sectorCode}.`}
      </p>
      <DataTable
        caption="Nifty 500 members and their sectors"
        columns={columns}
        rows={rows}
        rowKey={(member) => member.isin}
        empty={<p>No members match.</p>}
      />
    </Card>
  )
}

function PlacementEditor({ member, sectors }: { member: Member; sectors: readonly SectorSummary[] }) {
  const placement = usePlacement(member.isin)
  // The sector picked but not saved. Null while the select shows the saved one.
  const [draft, setDraft] = useState<string | null>(null)
  const choice = draft ?? member.sector_code
  const moving = choice !== member.sector_code
  const choiceName = sectors.find((item) => item.code === choice)?.name ?? choice

  return (
    <div className={styles.placement}>
      <div className={styles.placementControls}>
        <select
          aria-label={`Sector for ${member.name}`}
          value={choice}
          disabled={placement.isPending}
          onChange={(event) => setDraft(event.target.value === member.sector_code ? null : event.target.value)}
        >
          {sectors.map((item) => (
            <option key={item.code} value={item.code}>
              {item.name}
            </option>
          ))}
        </select>
        {(moving || member.basis !== 'manual') && (
          <Button
            variant={moving ? 'primary' : 'secondary'}
            disabled={placement.isPending}
            onClick={() =>
              placement.mutate({ kind: moving ? 'move' : 'confirm', sectorCode: choice }, { onSuccess: () => setDraft(null) })
            }
          >
            {placement.isPending ? 'Saving…' : moving ? 'Save' : 'Confirm'}{' '}
            <span className="sr-only">{`${member.name} ${moving ? 'to' : 'in'} ${choiceName}`}</span>
          </Button>
        )}
      </div>
      {placement.isError && (
        <p role="alert" className={styles.error}>
          {placement.error.message}
        </p>
      )}
    </div>
  )
}

function ConstituentUpload({ latest }: { latest: ImportRecord | null }) {
  const upload = useUploadConstituents()
  const [file, setFile] = useState<File | null>(null)
  const [asOf, setAsOf] = useState('')
  const current = upload.data ?? latest

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file && asOf) upload.mutate({ file, asOf })
  }

  return (
    <Card
      title="Constituent file"
      description="The Nifty 500 list from niftyindices.com, uploaded as downloaded."
    >
      <p className={styles.explain}>
        A file replaces the membership as of the date you give it. Companies it no longer lists leave on that date
        and new ones join. Files load in date order, so a date on or before the current file's is refused. Sectors you
        confirmed or set by hand stay as they are. Files must be 1 MiB or smaller. The whole file loads or none of it does.
      </p>
      <form className={styles.filters} onSubmit={submit}>
        <label className={styles.field}>
          <span>Nifty 500 CSV</span>
          <input type="file" accept=".csv,text/csv" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <label className={styles.field}>
          <span>As of</span>
          <input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} />
        </label>
        <Button type="submit" variant="primary" disabled={!file || !asOf || upload.isPending}>
          {upload.isPending ? 'Uploading…' : 'Upload'}
        </Button>
      </form>
      {upload.isError && (
        <p role="alert" className={styles.error}>
          {upload.error.message}
        </p>
      )}
      {upload.data && (
        <p role="status" className={styles.loaded}>
          Loaded {upload.data.artifact.name} as of {formatIstDate(upload.data.as_of)}.{' '}
          {upload.data.to_review === 1 ? '1 placement needs' : `${upload.data.to_review} placements need`} review.
        </p>
      )}
      {current && <ImportSummary record={current} />}
    </Card>
  )
}

function ImportSummary({ record }: { record: ImportRecord }) {
  return (
    <dl className={styles.summary}>
      <div>
        <dt>As of</dt>
        <dd>{formatIstDate(record.as_of)}</dd>
      </div>
      <div>
        <dt>Companies listed</dt>
        <dd className="tabular">{record.members}</dd>
      </div>
      <div>
        <dt>Joined</dt>
        <dd className="tabular">{record.added}</dd>
      </div>
      <div>
        <dt>Left</dt>
        <dd className="tabular">{record.removed}</dd>
      </div>
      <div>
        <dt>Placeholder rows skipped</dt>
        <dd className="tabular">{record.skipped}</dd>
      </div>
      <div>
        <dt>Loaded</dt>
        <dd>{formatIstDateTime(record.imported_at)}</dd>
      </div>
      <div>
        <dt>Raw file</dt>
        <dd>
          <a href={rawContentUrl(record.artifact.id)} target="_blank" rel="noreferrer">
            {record.artifact.name}
          </a>{' '}
          ({SOURCE_LABELS.nse_indices}, #{record.artifact.id})
        </dd>
      </div>
    </dl>
  )
}
