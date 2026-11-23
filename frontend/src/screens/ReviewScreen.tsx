import { Inbox } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  useAcceptProposal,
  useAddProposalToTheme,
  useProposals,
  useRejectProposal,
  type Proposal,
} from '../api/extraction'
import { useThemes, type ThemeDetails } from '../api/themes'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StoredExcerpt } from '../components/StoredExcerpt'
import { formatScore } from '../lib/format'
import { DetailsFields, ReviewFields } from './themeFields'
import { EXPOSURES, HORIZON, labels, STAGE } from './themeLabels'
import styles from './ReviewScreen.module.css'

const REASON_MAX = 300

export function ReviewScreen() {
  return (
    <Page>
      <PageHeader
        title="Review"
        description="Themes OpenAI proposed from documents you marked as public. Every quote in a proposal waiting for review was found on its stored page. That shows the text is there, not that the theme follows from it. Nothing counts until you accept it."
      />
      <Waiting />
      <AutoRejected />
    </Page>
  )
}

function asDetails(proposal: Proposal): ThemeDetails {
  const { geography, driver, direction, horizon, stage } = proposal
  return { title: proposal.title.slice(0, 200), geography, driver, direction, horizon, stage }
}

function Waiting() {
  const waiting = useProposals('awaiting_review')
  return (
    <Card title="Waiting for review" description="Newest document first, in the order OpenAI proposed them.">
      {waiting.isPending && <p role="status">Loading the proposals.</p>}
      {waiting.isError && (
        <p role="alert" className={styles.error}>
          {waiting.error.message}
        </p>
      )}
      {waiting.data?.length === 0 && (
        <EmptyState icon={Inbox} title="Nothing to review" compact>
          <p>
            Mark a public document in <Link to="/sources">Sources</Link> and ask for themes. Proposals arrive here.
          </p>
        </EmptyState>
      )}
      <ul className={styles.list}>
        {waiting.data?.map((proposal) => <ProposalItem key={proposal.id} proposal={proposal} />)}
      </ul>
    </Card>
  )
}

function ProposalBody({ proposal }: { proposal: Proposal }) {
  const details = asDetails(proposal)
  return (
    <>
      <div className={styles.header}>
        <span className={styles.title}>{proposal.title}</span>
        <span className={styles.hint}>
          {labels(details)} · {HORIZON[details.horizon]} · {STAGE[details.stage]}
        </span>
        <span className={styles.hint}>
          From “{proposal.document.title}” ({proposal.document.publisher})
        </span>
      </div>
      <ul className={styles.quotes} aria-label="Quotes">
        {proposal.quotes.map((quote, index) => (
          <li key={index} className={styles.quote}>
            <Link to={`/sources?document=${proposal.document.id}&page=${quote.page_number}`}>
              PDF page {quote.page_number}
            </Link>
            {quote.excerpt ? (
              <StoredExcerpt label="Stored text, with what comes before and after it" excerpt={quote.excerpt} />
            ) : (
              <p className={styles.quoteText}>
                “{quote.quote}” <span className={styles.error}>{quote.result.replace(/_/g, ' ')}</span>
              </p>
            )}
          </li>
        ))}
      </ul>
      {proposal.sectors.length > 0 && (
        <ul className={styles.sectors} aria-label="Sectors it may move">
          {proposal.sectors.map((sector) => (
            <li key={sector.sector_code}>
              <span className={styles.title}>
                {sector.positive ? '+' : '−'} {sector.sector_name}
              </span>{' '}
              <span className={styles.hint}>{sector.reason}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

type Mode = 'idle' | 'accept' | 'add'

function ProposalItem({ proposal }: { proposal: Proposal }) {
  const [mode, setMode] = useState<Mode>('idle')
  const reject = useRejectProposal(proposal.id)
  return (
    <li className={styles.item} aria-label={proposal.title}>
      <ProposalBody proposal={proposal} />
      {mode === 'idle' && (
        <div className={styles.actions}>
          <Button variant="primary" onClick={() => setMode('accept')}>
            Accept as a new theme
          </Button>
          <Button onClick={() => setMode('add')}>Add to a theme</Button>
          <Button variant="ghost" disabled={reject.isPending} onClick={() => reject.mutate()}>
            Reject
          </Button>
        </div>
      )}
      {reject.isError && (
        <p role="alert" className={styles.error}>
          {reject.error.message}
        </p>
      )}
      {mode === 'accept' && <AcceptForm proposal={proposal} onCancel={() => setMode('idle')} />}
      {mode === 'add' && <AddToTheme proposal={proposal} onCancel={() => setMode('idle')} />}
    </li>
  )
}

interface ExposureDraft {
  sectorCode: string
  sectorName: string
  include: boolean
  exposure: number
  reason: string
}

function AcceptForm({ proposal, onCancel }: { proposal: Proposal; onCancel: () => void }) {
  const accept = useAcceptProposal(proposal.id)
  const [details, setDetails] = useState(() => asDetails(proposal))
  const [strength, setStrength] = useState(1)
  const [reviewBy, setReviewBy] = useState('')
  const [exposures, setExposures] = useState<ExposureDraft[]>(() =>
    proposal.sectors.map((sector) => ({
      sectorCode: sector.sector_code,
      sectorName: sector.sector_name,
      include: true,
      exposure: sector.positive ? 1 : -1,
      reason: sector.reason.slice(0, REASON_MAX),
    })),
  )
  const chosen = exposures.filter((draft) => draft.include)
  const ready = details.title.trim() !== '' && chosen.every((draft) => draft.reason.trim() !== '')

  function update(index: number, change: Partial<ExposureDraft>) {
    setExposures((drafts) => drafts.map((draft, at) => (at === index ? { ...draft, ...change } : draft)))
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready) return
    accept.mutate({
      details,
      strength,
      review_by: reviewBy || null,
      exposures: chosen.map((draft) => ({
        sector_code: draft.sectorCode,
        exposure: draft.exposure,
        reason: draft.reason,
      })),
    })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Accept as a new theme">
      <DetailsFields value={details} onChange={setDetails} />
      <ReviewFields strength={strength} reviewBy={reviewBy} onStrength={setStrength} onReviewBy={setReviewBy} />
      {exposures.length > 0 && (
        <fieldset className={styles.exposures}>
          <legend>Sector exposures</legend>
          <p className={styles.hint}>
            OpenAI&apos;s signs are a starting point. Most are its inference, not the document&apos;s words.
          </p>
          {exposures.map((draft, index) => (
            <div key={draft.sectorCode} className={styles.exposure}>
              <label className={styles.inline}>
                <input
                  type="checkbox"
                  checked={draft.include}
                  onChange={(event) => update(index, { include: event.target.checked })}
                />
                <span>{draft.sectorName}</span>
              </label>
              <label className={styles.inline}>
                <span className="sr-only">Exposure for {draft.sectorName}</span>
                <NativeSelect
                  value={draft.exposure}
                  disabled={!draft.include}
                  onChange={(event) => update(index, { exposure: Number(event.target.value) })}
                >
                  {EXPOSURES.map((value) => (
                    <option key={value} value={value}>
                      {formatScore(String(value))}
                    </option>
                  ))}
                </NativeSelect>
              </label>
              <label className={styles.reason}>
                <span className="sr-only">Reason for {draft.sectorName}</span>
                <Input
                  type="text"
                  maxLength={REASON_MAX}
                  value={draft.reason}
                  disabled={!draft.include}
                  onChange={(event) => update(index, { reason: event.target.value })}
                />
              </label>
            </div>
          ))}
        </fieldset>
      )}
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || accept.isPending}>
          {accept.isPending ? 'Saving…' : 'Save theme'}
        </Button>
        <Button onClick={onCancel} disabled={accept.isPending}>
          Cancel
        </Button>
      </div>
      {accept.isError && (
        <p role="alert" className={styles.error}>
          {accept.error.message}
        </p>
      )}
    </form>
  )
}

function AddToTheme({ proposal, onCancel }: { proposal: Proposal; onCancel: () => void }) {
  const add = useAddProposalToTheme(proposal.id)
  const themes = useThemes().data?.themes.filter((theme) => theme.status === 'active') ?? []
  const [themeId, setThemeId] = useState('')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (themeId !== '') add.mutate(Number(themeId))
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Add to a theme">
      <label className={styles.field}>
        <span>Theme</span>
        <NativeSelect value={themeId} onChange={(event) => setThemeId(event.target.value)}>
          <option value="">Choose an active theme</option>
          {themes.map((theme) => (
            <option key={theme.id} value={theme.id}>
              {theme.title}
            </option>
          ))}
        </NativeSelect>
      </label>
      <p className={styles.hint}>Its quotes become further evidence. The theme&apos;s strength and exposures stay as they are.</p>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={themeId === '' || add.isPending}>
          {add.isPending ? 'Adding…' : 'Add quotes'}
        </Button>
        <Button onClick={onCancel} disabled={add.isPending}>
          Cancel
        </Button>
      </div>
      {add.isError && (
        <p role="alert" className={styles.error}>
          {add.error.message}
        </p>
      )}
    </form>
  )
}

function AutoRejected() {
  const rejected = useProposals('auto_rejected')
  if (!rejected.data || rejected.data.length === 0) return null
  return (
    <Card
      title="Auto-rejected"
      description="A quote failed the check on its page, or the proposal repeated another. You can still enter the theme by hand on Themes."
    >
      <ul className={styles.list}>
        {rejected.data.map((proposal) => (
          <li key={proposal.id} className={styles.item}>
            <details>
              <summary>
                <span className={styles.title}>{proposal.title}</span>{' '}
                <span className={styles.hint}>{proposal.reasons.join('; ')}</span>
              </summary>
              <ProposalBody proposal={proposal} />
            </details>
          </li>
        ))}
      </ul>
    </Card>
  )
}
