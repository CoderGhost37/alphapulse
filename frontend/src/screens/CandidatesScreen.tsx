import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  useCandidate,
  useCandidateBoard,
  useSetCandidateState,
  useSetThesis,
  useStartResearch,
  type BoardRow,
  type CandidateBoard,
  type BoardState,
  type CandidateDetail,
  type CandidateState,
  type SectorReading,
  type Thesis,
} from '../api/candidates'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Textarea } from '../components/ui/textarea'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Sheet } from '../components/Sheet'
import { formatIstDateTime, formatZ } from '../lib/format'
import styles from './CandidatesScreen.module.css'
import { ProposalCard } from './ProposalCard'
import { STATE_NAMES } from './candidateLabels'
import { STAGES } from './stageLabels'

const STATE_HINTS: Record<BoardState, ReactNode> = {
  screened: 'On the newest run’s shortlist and not started. Open one to start research.',
  researching: 'Started and not decided.',
  candidate: 'Decided: worth buying, with a thesis.',
  watchlist: (
    <>
      Candidates you are watching, with their end-of-day readings on the <Link to="/watchlist">Watchlist</Link>.
    </>
  ),
  rejected: 'Decided against, each with its reason. Reopen one to research it again.',
}

/** The moves each stored state allows, as the API enforces them, in the order the sheet shows them. */
const MOVES: Record<CandidateState, readonly { to: CandidateState; label: string }[]> = {
  researching: [
    { to: 'candidate', label: 'Make candidate' },
    { to: 'rejected', label: 'Reject' },
  ],
  candidate: [
    { to: 'watchlist', label: 'Add to watchlist' },
    { to: 'researching', label: 'Back to researching' },
    { to: 'rejected', label: 'Reject' },
  ],
  watchlist: [
    { to: 'candidate', label: 'Back to candidate' },
    { to: 'rejected', label: 'Reject' },
  ],
  rejected: [{ to: 'researching', label: 'Reopen' }],
}

const FIELDS: readonly { key: keyof Thesis; label: string; words: string; needed: boolean }[] = [
  { key: 'why_company', label: 'Why this company', words: 'why this company', needed: true },
  { key: 'why_now', label: 'Why now', words: 'why now', needed: true },
  { key: 'must_go_right', label: 'What must go right', words: 'what must go right', needed: false },
  {
    key: 'proves_wrong',
    label: 'What would prove the thesis wrong',
    words: 'what would prove the thesis wrong',
    needed: true,
  },
  { key: 'exit_triggers', label: 'Exit triggers', words: 'the exit triggers', needed: false },
]
const FIELD_LENGTH = 2000

function words(items: readonly string[]): string {
  return items.length <= 1 ? (items[0] ?? '') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`
}

/** The thesis fields a candidate needs that `thesis` leaves blank. */
function missing(thesis: Partial<Record<keyof Thesis, string | null>> | null | undefined): string[] {
  return FIELDS.filter((field) => field.needed && !(thesis?.[field.key] ?? '').trim()).map((field) => field.words)
}

export function CandidatesScreen() {
  const board = useCandidateBoard()
  const [params, setParams] = useSearchParams()
  const [chosen, setChosen] = useState<BoardState>('screened')
  const filterId = useId()
  const open = params.get('isin')

  function openRow(isin: string | null) {
    setParams(isin ? { isin } : {}, { replace: true })
  }

  const groups = board.data?.groups ?? []
  const rows = groups.find((group) => group.state === chosen)?.rows ?? []
  const columns: readonly Column<BoardRow>[] = [
    {
      id: 'company',
      header: 'Company',
      cell: (row) => (
        <button type="button" className={styles.open} onClick={() => openRow(row.isin)}>
          <span className={styles.name}>{row.name}</span>
          <span className={styles.codes}>{row.symbol ?? row.isin}</span>
        </button>
      ),
    },
    { id: 'sector', header: 'Sector', cell: (row) => row.sector_name },
    { id: 'state', header: 'State', cell: (row) => STATE_NAMES[row.state] },
    {
      id: 'changed',
      header: 'Last change',
      cell: (row) => (row.changed_at ? formatIstDateTime(row.changed_at) : '–'),
    },
    {
      id: 'shortlist',
      header: 'Newest shortlist',
      cell: (row) => (row.on_shortlist ? 'On it' : <span className={styles.off}>Not on it</span>),
    },
  ]

  return (
    <Page>
      <PageHeader
        title="Candidates"
        description="The names you research by hand, from the newest run’s shortlist or anywhere in the Nifty 500, with your thesis and decision on each. Screened names are worked out from the shortlist when you open the board; everything you start is kept."
      />
      <Card title="Board" description={board.data ? runNote(board.data.run) : undefined}>
        {board.isPending && <LoadingSkeleton shapes={['list']}>Loading the board.</LoadingSkeleton>}
        {board.isError && (
          <p role="alert" className={styles.error}>
            {board.error.message}
          </p>
        )}
        {board.data && (
          <>
            <div role="group" aria-labelledby={filterId} className={styles.states}>
              <span id={filterId} className="sr-only">
                State
              </span>
              {groups.map((group) => (
                <button
                  key={group.state}
                  type="button"
                  aria-pressed={group.state === chosen}
                  className={styles.state}
                  onClick={() => setChosen(group.state)}
                >
                  {STATE_NAMES[group.state]} <span className="tabular">{group.rows.length}</span>
                </button>
              ))}
            </div>
            <p className={styles.hint}>{STATE_HINTS[chosen]}</p>
            <DataTable
              caption={`${STATE_NAMES[chosen]} names`}
              columns={columns}
              rows={rows}
              rowKey={(row) => row.isin}
              empty={<p className={styles.hint}>No name is {STATE_NAMES[chosen].toLowerCase()}.</p>}
            />
          </>
        )}
      </Card>
      <ProposalCard />
      <Sheet open={open !== null} onClose={() => openRow(null)} title="Candidate">
        {open !== null && <CandidateSheet key={open} isin={open} />}
      </Sheet>
    </Page>
  )
}

function runNote(run: CandidateBoard['run']): string {
  if (run === null) return 'No research run yet, so nothing is screened. Take one on the Sectors screen.'
  return `Screened names come from the shortlist of the run taken ${formatIstDateTime(run.taken_at)}, under the screen settings in force now.`
}

function CandidateSheet({ isin }: { isin: string }) {
  const found = useCandidate(isin)
  if (found.isPending) return <LoadingSkeleton shapes={['text']}>Loading the company and its context.</LoadingSkeleton>
  if (found.isError) {
    return (
      <p role="alert" className={styles.error}>
        {found.error.message}
      </p>
    )
  }
  const detail = found.data
  return (
    <div className={styles.sheet}>
      <header className={styles.heading}>
        <h3 className={styles.company}>{detail.name}</h3>
        <span className={styles.codes}>
          {detail.symbol ?? detail.isin} · {detail.sector_name}
        </span>
        <Link to={`/dossier/${detail.isin}`}>Open the dossier: peers, valuation and red flags</Link>
      </header>
      <Decision detail={detail} />
      {detail.candidate ? (
        <ThesisForm detail={detail} />
      ) : (
        <p className={styles.hint}>Start research to write a thesis.</p>
      )}
      <Context detail={detail} />
    </div>
  )
}

function Decision({ detail }: { detail: CandidateDetail }) {
  const start = useStartResearch()
  const move = useSetCandidateState()
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [refused, setRefused] = useState<string | null>(null)
  const reasonId = useId()
  const { candidate } = detail
  const busy = start.isPending || move.isPending

  function choose(to: CandidateState) {
    setRefused(null)
    if (to === 'rejected') {
      setRejecting(true)
      return
    }
    if (to === 'candidate') {
      const lacking = missing(detail.thesis)
      if (lacking.length > 0) {
        setRefused(`Write ${words(lacking)} in the thesis before making it a candidate.`)
        return
      }
    }
    move.mutate({ isin: detail.isin, state: to })
  }

  function reject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    move.mutate(
      { isin: detail.isin, state: 'rejected', reason },
      {
        onSuccess: () => {
          setRejecting(false)
          setReason('')
        },
      },
    )
  }

  const error = start.error ?? move.error
  return (
    <section className={styles.section} aria-label="Decision">
      <p className={styles.status}>
        <span className={styles.badge}>{detail.state ? STATE_NAMES[detail.state] : 'Not on the board'}</span>
        {candidate && <span className={styles.hint}>Last change {formatIstDateTime(candidate.changed_at)}</span>}
      </p>
      {candidate?.reject_reason && <p className={styles.reason}>Rejected: {candidate.reject_reason}</p>}
      {candidate?.state === 'watchlist' && (
        <p className={styles.hint}>
          On the <Link to="/watchlist">Watchlist</Link> with its end-of-day readings. Moving it out of watchlist takes it
          off. Its rule proposals are not built yet.
        </p>
      )}
      <div className={styles.actions}>
        {candidate === null ? (
          <Button variant="primary" disabled={busy} onClick={() => start.mutate({ isin: detail.isin })}>
            {start.isPending ? 'Starting…' : 'Start research'}
          </Button>
        ) : (
          MOVES[candidate.state].map((item) => (
            <Button
              key={item.to}
              variant={item.to === 'rejected' ? 'ghost' : 'secondary'}
              disabled={busy}
              onClick={() => choose(item.to)}
            >
              {item.label}
            </Button>
          ))
        )}
      </div>
      {rejecting && (
        <form className={styles.form} onSubmit={reject} aria-label="Reject">
          <label htmlFor={reasonId} className={styles.label}>
            Why reject it
          </label>
          <Textarea
            id={reasonId}
            rows={2}
            maxLength={500}
            value={reason}
            className={styles.textarea}
            onChange={(event) => setReason(event.target.value)}
            autoFocus
          />
          <div className={styles.actions}>
            <Button type="submit" variant="primary" disabled={busy || reason.trim() === ''}>
              Reject
            </Button>
            <Button onClick={() => setRejecting(false)}>Cancel</Button>
          </div>
          <p className={styles.hint}>A reason is needed, up to 500 characters.</p>
        </form>
      )}
      {refused && (
        <p role="alert" className={styles.error}>
          {refused}
        </p>
      )}
      {error && (
        <p role="alert" className={styles.error}>
          {error.message}
        </p>
      )}
    </section>
  )
}

function ThesisForm({ detail }: { detail: CandidateDetail }) {
  const save = useSetThesis()
  const saved = detail.thesis
  const [draft, setDraft] = useState<Thesis>({
    why_company: saved?.why_company ?? '',
    why_now: saved?.why_now ?? '',
    must_go_right: saved?.must_go_right ?? '',
    proves_wrong: saved?.proves_wrong ?? '',
    exit_triggers: saved?.exit_triggers ?? '',
  })
  const [refused, setRefused] = useState<string | null>(null)
  const decided = detail.state === 'candidate' || detail.state === 'watchlist'
  const stage = detail.sector_newest

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const lacking = missing(draft)
    if (decided && lacking.length > 0) {
      const who = detail.state === 'candidate' ? 'A candidate' : 'A watchlist name'
      setRefused(`${who} keeps why this company, why now and what would prove the thesis wrong. Fill in ${words(lacking)}.`)
      return
    }
    setRefused(null)
    save.mutate({ isin: detail.isin, thesis: draft })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Thesis">
      <h4 className={styles.subhead}>Thesis</h4>
      {FIELDS.map((field) => (
        <ThesisField
          key={field.key}
          label={field.label}
          needed={field.needed}
          value={draft[field.key] ?? ''}
          onChange={(value) => setDraft({ ...draft, [field.key]: value })}
          note={
            field.key === 'why_now' ? (
              <>
                {stage ? <StageText reading={stage} /> : 'No research run yet.'} <Link to="/sectors">Sectors</Link>
              </>
            ) : undefined
          }
        />
      ))}
      <p className={styles.hint}>
        Each field up to {FIELD_LENGTH.toLocaleString('en-IN')} characters. A candidate needs the three marked fields.
      </p>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save thesis'}
        </Button>
      </div>
      <p role="status" className={styles.saved}>
        {save.isSuccess && 'Thesis saved.'}
      </p>
      {refused && (
        <p role="alert" className={styles.error}>
          {refused}
        </p>
      )}
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}

function ThesisField({
  label,
  needed,
  value,
  onChange,
  note,
}: {
  label: string
  needed: boolean
  value: string
  onChange: (value: string) => void
  note?: ReactNode
}) {
  const id = useId()
  return (
    <div className={styles.field}>
      <label htmlFor={id} className={styles.label}>
        {label}
        {needed && <span className={styles.needed}> (needed for candidate)</span>}
      </label>
      {note && <span className={styles.hint}>{note}</span>}
      <Textarea
        id={id}
        rows={3}
        maxLength={FIELD_LENGTH}
        value={value}
        className={styles.textarea}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  )
}

function StageText({ reading }: { reading: SectorReading }) {
  const stage = reading.stage ? STAGES[reading.stage].name : 'No stage'
  return (
    <>
      Sector stage {stage}
      {reading.early ? ', early' : ''}, composite {formatZ(reading.composite)} in the run of{' '}
      {formatIstDateTime(reading.run.taken_at)}.
    </>
  )
}

function Context({ detail }: { detail: CandidateDetail }) {
  const { score, screen } = detail
  return (
    <section className={styles.section} aria-label="Context">
      <h4 className={styles.subhead}>Context, read now</h4>
      <dl className={styles.facts}>
        <dt>Sector in the newest run</dt>
        <dd>{detail.sector_newest ? <SectorText reading={detail.sector_newest} /> : 'No research run yet.'}</dd>
        {detail.candidate && (
          <>
            <dt>Sector when research started</dt>
            <dd>
              {detail.sector_started ? <SectorText reading={detail.sector_started} /> : 'No run when it was started.'}
            </dd>
          </>
        )}
        <dt>Company score now</dt>
        <dd>
          {score.rank !== null ? (
            <>
              {formatZ(score.composite, 4)}, {score.rank} of {score.ranked} in {detail.sector_name}
              {score.partial ? ' (partial)' : ''}
            </>
          ) : score.member ? (
            `No company score: too few metrics with a value in ${detail.sector_name}.`
          ) : (
            'Not a Nifty 500 member in its sector now.'
          )}
        </dd>
        <dt>Screen now</dt>
        <dd>
          {screen === null
            ? 'No research run yet.'
            : screen.passes
              ? `On the shortlist of the run taken ${formatIstDateTime(screen.run.taken_at)}.`
              : `Dropped at ${screen.step_name}: ${screen.reason}`}
        </dd>
      </dl>
    </section>
  )
}

function SectorText({ reading }: { reading: SectorReading }) {
  return (
    <span className={styles.stack}>
      <span>
        {reading.stage ? STAGES[reading.stage].name : 'No stage'}
        {reading.early ? ', early' : ''}, composite {formatZ(reading.composite)}
      </span>
      <span className={styles.codes}>Run of {formatIstDateTime(reading.run.taken_at)}</span>
    </span>
  )
}
