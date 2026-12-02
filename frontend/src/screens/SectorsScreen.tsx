import { Layers } from 'lucide-react'
import { useId, useMemo, useState, type FormEvent } from 'react'
import { rawContentUrl, SOURCE_LABELS } from '../api/macro'
import {
  CAP_LIST_LIMIT,
  useCapLists,
  useLatestPlacement,
  usePlacement,
  useUniverse,
  useUploadCapList,
  useUploadConstituents,
  type CapCategory,
  type CapImport,
  type CapList,
  type ImportRecord,
  type Member,
  type MemberCap,
  type SectorBasis,
  type SectorSummary,
  type Universe,
} from '../api/universe'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatCrore, formatIstDate, formatIstDateTime } from '../lib/format'
import { ActivityCard } from './ActivityCard'
import { CompaniesCard } from './CompaniesCard'
import { ScoresCard } from './ScoresCard'
import { SectorBacktestCard } from './SectorBacktestCard'
import styles from './SectorsScreen.module.css'

const BASIS: Record<SectorBasis, { label: string; status?: Status }> = {
  industry: { label: 'NSE industry' },
  name_rule: { label: 'Needs review', status: 'warning' },
  manual: { label: 'Set by hand', status: 'ok' },
}

const CATEGORY: Record<CapCategory, string> = {
  large: 'Large cap',
  mid: 'Mid cap',
  small: 'Small cap',
}
const CAP_FILTERS = ['large', 'mid', 'small', 'not_in_list'] as const
type CapFilter = 'all' | (typeof CAP_FILTERS)[number]
const CAP_FILTER_LABELS: Record<(typeof CAP_FILTERS)[number], string> = {
  ...CATEGORY,
  not_in_list: 'Not in AMFI list',
}

function capFilter(value: string): CapFilter {
  return CAP_FILTERS.find((key) => key === value) ?? 'all'
}

function capKey(cap: MemberCap): CapFilter | 'not_loaded' {
  return cap.status === 'listed' ? cap.category : cap.status
}

function CapCell({ cap }: { cap: MemberCap }) {
  switch (cap.status) {
    case 'listed':
      return (
        <span className={styles.company} title={`AMFI's six-month average: ${cap.average_crore} crore`}>
          {CATEGORY[cap.category]}
          <span className={styles.codes}>
            Rank {cap.rank} · {formatCrore(cap.average_crore)}
          </span>
        </span>
      )
    case 'not_in_list':
      return <StatusBadge status="warning" label="Not in AMFI list" />
    case 'not_loaded':
      return <span className={styles.muted}>Not loaded</span>
    default: {
      const unknown: never = cap
      return unknown
    }
  }
}

function sixMonths(periodEnd: string): string {
  return `the six months ended ${formatIstDate(periodEnd)}`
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
        description="The sector each Nifty 500 member is studied in, and why. Name rules split NSE's Financial Services into banks, NBFCs, insurance and capital markets, so each of those waits for you to confirm or change it. Sector scores snapshot the built factors, macro tailwind and activity acceleration; the other five come later."
      />
      {universe.isPending && <LoadingSkeleton shapes={['table']}>Loading the Nifty 500.</LoadingSkeleton>}
      {universe.isError && <p role="alert">{universe.error.message}</p>}
      {universe.data && <Members universe={universe.data} />}
      <ConstituentUpload latest={universe.data?.latest_import ?? null} />
      <CapListCard universe={universe.data ?? null} />
      <ScoresCard />
      <SectorBacktestCard />
      <CompaniesCard sectors={universe.data?.sectors ?? []} />
      <ActivityCard />
    </Page>
  )
}

function Members({ universe }: { universe: Universe }) {
  const [sector, setSector] = useState('all')
  const [cap, setCap] = useState<CapFilter>('all')
  const [reviewOnly, setReviewOnly] = useState(false)
  const [search, setSearch] = useState('')
  const sectorId = useId()
  const capId = useId()
  const latest = useLatestPlacement()

  const names = useMemo(() => new Map(universe.sectors.map((item) => [item.code, item.name])), [universe.sectors])
  const rows = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean)
    return universe.members.filter(
      (member) =>
        (sector === 'all' || member.sector_code === sector) &&
        (cap === 'all' || capKey(member.cap) === cap) &&
        (!reviewOnly || member.basis === 'name_rule') &&
        matches(member, words),
    )
  }, [universe.members, sector, cap, reviewOnly, search])

  const counts: Record<SectorBasis, number> = { industry: 0, name_rule: 0, manual: 0 }
  for (const member of universe.members) counts[member.basis] += 1
  const capCounts = countCaps(universe.members)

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
          {universe.on_upstox !== null && !member.on_upstox && (
            <span className={styles.flag}>
              <StatusBadge status="warning" label="Not on Upstox" />
            </span>
          )}
        </span>
      ),
    },
    { id: 'cap', header: 'Market cap (AMFI)', cell: (member) => <CapCell cap={member.cap} /> },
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
      description={[
        universe.latest_import && `${universe.index_code} as of ${formatIstDate(universe.latest_import.as_of)}.`,
        universe.cap_list
          ? `Market caps from AMFI's list for ${sixMonths(universe.cap_list.period_end)}.`
          : 'No AMFI market-cap list is loaded yet.',
      ]
        .filter(Boolean)
        .join(' ')}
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
        <div>
          <dt>On Upstox</dt>
          <dd className="tabular">
            {universe.on_upstox === null
              ? 'Not synced yet'
              : `${universe.on_upstox} of ${universe.members.length}`}
          </dd>
        </div>
      </dl>
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={sectorId}>Sector</label>
          <NativeSelect id={sectorId} value={sector} onChange={(event) => setSector(event.target.value)}>
            <option value="all">All sectors</option>
            {universe.sectors.map((item) => (
              <option key={item.code} value={item.code}>
                {item.name} ({item.members}
                {item.to_review > 0 ? `, ${item.to_review} to review` : ''})
              </option>
            ))}
          </NativeSelect>
        </div>
        {universe.cap_list && (
          <div className={styles.field}>
            <label htmlFor={capId}>Market cap</label>
            <NativeSelect id={capId} value={cap} onChange={(event) => setCap(capFilter(event.target.value))}>
              <option value="all">All market caps</option>
              {CAP_FILTERS.map((key) => (
                <option key={key} value={key}>
                  {CAP_FILTER_LABELS[key]} ({capCounts[key]})
                </option>
              ))}
            </NativeSelect>
          </div>
        )}
        <label className={styles.field}>
          <span>Search</span>
          <Input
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

function countCaps(members: readonly Member[]): Record<CapFilter | 'not_loaded', number> {
  const counts = { all: members.length, large: 0, mid: 0, small: 0, not_in_list: 0, not_loaded: 0 }
  for (const member of members) counts[capKey(member.cap)] += 1
  return counts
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
        <NativeSelect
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
        </NativeSelect>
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
          <Input type="file" accept=".csv,text/csv" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </label>
        <label className={styles.field}>
          <span>As of</span>
          <Input type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} />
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
          <PortfolioOnly fallback={record.artifact.name}>
            <a href={rawContentUrl(record.artifact.id)} target="_blank" rel="noreferrer">
              {record.artifact.name}
            </a>
          </PortfolioOnly>{' '}
          ({SOURCE_LABELS.nse_indices}, #{record.artifact.id})
        </dd>
      </div>
    </dl>
  )
}

function outcomeText(result: CapImport): string {
  const { uploaded, in_use: inUse } = result
  switch (result.outcome) {
    case 'in_use':
      return `Loaded ${uploaded.file.name}. AMFI's list for ${sixMonths(uploaded.period_end)} is now in use.`
    case 'history':
      return `Kept ${uploaded.file.name} as history. It covers ${sixMonths(uploaded.period_end)}, and the list for ${sixMonths(inUse.period_end)} stays in use.`
    case 'unchanged':
      return `This file is already the latest list for ${sixMonths(uploaded.period_end)}. Nothing changed.`
    default: {
      const unknown: never = result.outcome
      return unknown
    }
  }
}

function CapListCard({ universe }: { universe: Universe | null }) {
  const upload = useUploadCapList()
  const [file, setFile] = useState<File | null>(null)
  const inUse = universe?.cap_list ?? null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file) upload.mutate(file)
  }

  return (
    <Card
      title="AMFI market-cap list"
      description="AMFI's half-yearly ranking of listed securities by average market cap, uploaded as downloaded from amfiindia.com."
    >
      <p className={styles.explain}>
        Each security gets SEBI's category from its rank: 1 to 100 large cap, 101 to 250 mid cap, 251 on small cap.
        Members are matched by exact ISIN, so a company whose ISIN changed shows as not in the list. The period comes
        from the file's title. A list for an older period is kept as history. Uploading the latest file for a
        period again changes nothing. Files must be 4 MiB or smaller. The whole file loads or none of it does.
      </p>
      <form className={styles.filters} onSubmit={submit}>
        <label className={styles.field}>
          <span>AMFI XLSX</span>
          <Input
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
        </label>
        <Button type="submit" variant="primary" disabled={!file || upload.isPending}>
          {upload.isPending ? 'Uploading…' : 'Upload AMFI list'}
        </Button>
      </form>
      {upload.isError && (
        <p role="alert" className={styles.error}>
          {upload.error.message}
        </p>
      )}
      {upload.data && (
        <p role="status" className={upload.data.outcome === 'in_use' ? styles.loaded : styles.explain}>
          {outcomeText(upload.data)}
        </p>
      )}
      {inUse && universe && <CapListSummary capList={inUse} members={universe.members} />}
      {/* Mounted only once a list exists, so a first visit asks for no captures. */}
      {inUse && <CapCaptures />}
    </Card>
  )
}

function CapListSummary({ capList, members }: { capList: CapList; members: readonly Member[] }) {
  const counts = countCaps(members)
  return (
    <dl className={styles.summary} aria-label="AMFI list in use">
      <div>
        <dt>In use: six months ended</dt>
        <dd>{formatIstDate(capList.period_end)}</dd>
      </div>
      <div>
        <dt>Securities ranked</dt>
        <dd className="tabular">{capList.entries}</dd>
      </div>
      <div>
        <dt>Captured</dt>
        <dd>{formatIstDateTime(capList.captured_at)}</dd>
      </div>
      <div>
        <dt>Nifty 500 members</dt>
        <dd className="tabular">
          {counts.large} large · {counts.mid} mid · {counts.small} small · {counts.not_in_list} not in the list
        </dd>
      </div>
      <div>
        <dt>File</dt>
        <dd>
          <a href={rawContentUrl(capList.file.id)}>Download as uploaded (unchanged file)</a>{' '}
          <span className={styles.codes}>
            {capList.file.name} ({SOURCE_LABELS.amfi}, #{capList.file.id})
          </span>
        </dd>
      </div>
    </dl>
  )
}

function CapCaptures() {
  const lists = useCapLists()
  const columns: readonly Column<CapList>[] = [
    { id: 'period', header: 'Six months ended', cell: (list) => formatIstDate(list.period_end) },
    { id: 'entries', header: 'Securities', numeric: true, cell: (list) => list.entries },
    { id: 'captured', header: 'Captured', cell: (list) => formatIstDateTime(list.captured_at) },
    {
      id: 'status',
      header: 'Status',
      cell: (list) => (list.in_use ? <StatusBadge status="ok" label="In use" /> : 'History'),
    },
    {
      id: 'file',
      header: 'File',
      cell: (list) => (
        <span className={styles.company}>
          <a href={rawContentUrl(list.file.id)}>
            Download as uploaded (unchanged file)
            <span className="sr-only">{`, ${list.file.name} captured ${formatIstDateTime(list.captured_at)}`}</span>
          </a>
          <span className={styles.codes}>{list.file.name}</span>
        </span>
      ),
    },
  ]
  if (lists.isPending) return <LoadingSkeleton shapes={['table']}>Loading the AMFI lists.</LoadingSkeleton>
  if (lists.isError) return <p className={styles.error}>{lists.error.message}</p>
  return (
    <>
      <h3 className={styles.subheading}>Lists loaded</h3>
      <DataTable caption="AMFI lists loaded" columns={columns} rows={lists.data} rowKey={(list) => String(list.capture_id)} />
      {lists.data.length === CAP_LIST_LIMIT && (
        <p className={styles.explain}>The latest {CAP_LIST_LIMIT} uploads are shown.</p>
      )}
    </>
  )
}
