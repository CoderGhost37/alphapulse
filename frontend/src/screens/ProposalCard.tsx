import { useId, useState, type FormEvent } from 'react'
import {
  useProposal,
  useProposalSettings,
  useSetProposalSettings,
  type MixRow,
  type PortfolioProposal,
  type PortfolioSector,
  type PortfolioStock,
  type ProposalSource,
  type StockWeighting,
} from '../api/proposal'
import type { Bucket } from '../api/screen'
import { useResearchRuns } from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { formatIstDateTime, formatPercent, formatPoints, formatRatio, formatZ } from '../lib/format'
import styles from './ProposalCard.module.css'
import form from './ScoresCard.module.css'

const SOURCES: readonly { key: ProposalSource; label: string; hint: string }[] = [
  {
    key: 'candidates',
    label: 'Candidates and watchlist',
    hint: 'Your candidate and watchlist names, in their current sectors.',
  },
  {
    key: 'shortlist',
    label: 'Shortlist preview',
    hint: 'The run’s shortlist under the screen settings in force, as a preview before you decide.',
  },
]

const WEIGHTINGS: Record<StockWeighting, string> = {
  equal: 'Equal within a sector',
  score: 'By company score',
}
const WEIGHTING_KEYS = ['equal', 'score'] as const satisfies readonly StockWeighting[]

const BUCKETS: Record<Bucket, string> = {
  large: 'Large cap',
  mid: 'Mid cap',
  small: 'Small cap',
  not_in_list: 'Not in AMFI list',
  not_loaded: 'No AMFI list',
}

const MODES = { concentrated: 'concentrated', benchmark_tilt: 'benchmark tilt' } as const

export function ProposalCard() {
  const runs = useResearchRuns()
  const [chosenRun, setChosenRun] = useState<number | null>(null)
  const [source, setSource] = useState<ProposalSource>('candidates')
  const found = useProposal(chosenRun, source)
  const runId = useId()
  const sourceId = useId()
  const list = runs.data ?? []
  const shown = chosenRun ?? found.data?.run?.id ?? list[0]?.id ?? null

  return (
    <Card
      title="Portfolio proposal"
      description="Target weights per stock from a research run’s sector weights and your decisions. This is a proposal, not an order: you place every order yourself. It is worked out when you open it, under the sector weight and proposal settings in force now."
    >
      <div className={styles.controls}>
        {shown !== null && list.length > 0 && (
          <div className={form.field}>
            <label htmlFor={runId}>Run</label>
            <NativeSelect id={runId} value={shown} onChange={(event) => setChosenRun(Number(event.target.value))}>
              {list.map((run) => (
                <option key={run.id} value={run.id}>
                  {formatIstDateTime(run.taken_at)}
                  {run.by_schedule ? ', monthly job' : ''}
                </option>
              ))}
            </NativeSelect>
          </div>
        )}
        <div role="group" aria-labelledby={sourceId} className={styles.sources}>
          <span id={sourceId} className="sr-only">
            Names
          </span>
          {SOURCES.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={item.key === source}
              className={styles.source}
              onClick={() => setSource(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>
      <p className={styles.hint}>{SOURCES.find((item) => item.key === source)?.hint}</p>
      {found.isPending && <LoadingSkeleton shapes={['summary', 'table']}>Working out the proposal.</LoadingSkeleton>}
      {found.isError && (
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
      )}
      {found.data && <ProposalBody proposal={found.data} />}
      <SettingsForm />
    </Card>
  )
}

function SectorBlock({ sector, score }: { sector: PortfolioSector; score: boolean }) {
  const columns: readonly Column<PortfolioStock>[] = [
    {
      id: 'company',
      header: 'Company',
      cell: (stock) => (
        <span className={styles.company}>
          <span>{stock.name}</span>
          <span className={styles.codes}>{stock.symbol ?? stock.isin}</span>
        </span>
      ),
    },
    { id: 'weight', header: 'Weight', numeric: true, cell: (stock) => formatPercent(stock.weight) },
    { id: 'score', header: 'Company score', numeric: true, cell: (stock) => formatZ(stock.composite) },
    ...(score
      ? [{ id: 'term', header: 'exp(score)', numeric: true, cell: (stock: PortfolioStock) => formatRatio(stock.term) }]
      : []),
    { id: 'bucket', header: 'Bucket', cell: (stock) => BUCKETS[stock.bucket] },
    { id: 'note', header: 'Note', cell: (stock) => stock.detail ?? '–' },
  ]
  return (
    <section className={styles.sector} aria-label={sector.sector_name}>
      <h3 className={styles.sectorName}>{sector.sector_name}</h3>
      <p className={styles.hint}>
        Run weight {formatPercent(sector.run_weight)}, placed {formatPercent(sector.weight)}
        {sector.capped ? ', held at the sector cap' : ''}.
      </p>
      <DataTable
        caption={`${sector.sector_name} names`}
        columns={columns}
        rows={sector.stocks}
        rowKey={(stock) => stock.isin}
      />
    </section>
  )
}

function MixTable({ mix }: { mix: readonly MixRow[] }) {
  const target = mix.some((row) => row.target !== null)
  const columns: readonly Column<MixRow>[] = [
    { id: 'bucket', header: 'Bucket', cell: (row) => BUCKETS[row.bucket] },
    { id: 'weight', header: 'Of the book', numeric: true, cell: (row) => formatPercent(row.weight) },
    { id: 'share', header: 'Of the invested part', numeric: true, cell: (row) => formatPercent(row.share) },
    ...(target
      ? [
          {
            id: 'target',
            header: 'Target',
            numeric: true,
            cell: (row: MixRow) => (row.target === null ? '–' : `${row.target}%`),
          },
          { id: 'gap', header: 'Gap', numeric: true, cell: (row: MixRow) => formatPoints(row.gap) },
        ]
      : []),
  ]
  return (
    <>
      <h3 className={styles.heading}>Large, mid and small caps</h3>
      <p className={styles.hint}>
        AMFI’s bucket at the run’s moment.{' '}
        {target
          ? 'The gap is the share of the invested part less your target; it is shown, never enforced.'
          : 'No target mix is set; set one below to see the gap.'}
      </p>
      <DataTable caption="Market-cap mix" columns={columns} rows={mix} rowKey={(row) => row.bucket} />
    </>
  )
}

function ProposalBody({ proposal }: { proposal: PortfolioProposal }) {
  const score = proposal.settings.stock_weighting === 'score'
  return (
    <>
      {proposal.run && (
        <p className={styles.note}>
          Sector weights from the run taken {formatIstDateTime(proposal.run.taken_at)}, in{' '}
          {MODES[proposal.allocation_mode]} mode. Invested {formatPercent(proposal.invested)}, unallocated{' '}
          {formatPercent(proposal.unallocated)}.
        </p>
      )}
      {proposal.detail && <p className={styles.note}>{proposal.detail}</p>}
      {proposal.sectors.map((sector) => (
        <SectorBlock key={sector.sector_code} sector={sector} score={score} />
      ))}
      {proposal.run && proposal.sectors.length === 0 && !proposal.detail && (
        <p className={styles.note}>No chosen name is in a sector this run holds.</p>
      )}
      {proposal.shortfalls.length > 0 && (
        <>
          <h3 className={styles.heading}>Unallocated, held as cash: {formatPercent(proposal.unallocated)}</h3>
          <ul className={styles.list} aria-label="Unallocated">
            {proposal.shortfalls.map((part) => (
              <li key={`${part.shortfall}-${part.sector_code ?? 'run'}`}>
                <span className="tabular">{formatPercent(part.weight)}</span> {part.detail}
              </li>
            ))}
          </ul>
        </>
      )}
      {proposal.outside.length > 0 && (
        <>
          <h3 className={styles.heading}>Not in a held sector</h3>
          <ul className={styles.list} aria-label="Not in a held sector">
            {proposal.outside.map((item) => (
              <li key={item.isin}>{item.detail}</li>
            ))}
          </ul>
        </>
      )}
      {proposal.mix.length > 0 && <MixTable mix={proposal.mix} />}
      <h3 className={styles.heading}>Waiting for holdings</h3>
      <ul className={styles.list} aria-label="Waiting for holdings">
        {proposal.waiting.map((item) => (
          <li key={item.item}>{item.detail}</li>
        ))}
      </ul>
    </>
  )
}

interface Draft {
  stock_weighting?: StockWeighting
  stock_cap?: string
  sector_cap?: string
  mix_on?: boolean
  large?: string
  mid?: string
  small?: string
}

function SettingsForm() {
  const settings = useProposalSettings()
  const save = useSetProposalSettings()
  const [draft, setDraft] = useState<Draft>({})
  const weightingId = useId()

  if (settings.isPending) return <LoadingSkeleton shapes={['form']}>Loading the proposal settings.</LoadingSkeleton>
  if (settings.isError) {
    return (
      <p role="alert" className={styles.error}>
        {settings.error.message}
      </p>
    )
  }
  const saved = settings.data
  const weighting = draft.stock_weighting ?? saved.stock_weighting
  const stockCap = draft.stock_cap ?? String(saved.stock_cap)
  const sectorCap = draft.sector_cap ?? String(saved.sector_cap)
  const mixOn = draft.mix_on ?? saved.mix_target !== null
  const large = draft.large ?? (saved.mix_target ? String(saved.mix_target.large) : '')
  const mid = draft.mid ?? (saved.mix_target ? String(saved.mix_target.mid) : '')
  const small = draft.small ?? (saved.mix_target ? String(saved.mix_target.small) : '')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate(
      {
        stock_weighting: weighting,
        stock_cap: stockCap,
        sector_cap: sectorCap,
        mix_target: mixOn ? { large, mid, small } : null,
      },
      { onSuccess: () => setDraft({}) },
    )
  }

  function percentField(label: string, value: string, key: 'stock_cap' | 'sector_cap' | 'large' | 'mid' | 'small') {
    return (
      <label className={form.field}>
        <span>{label}</span>
        <Input
          inputMode="numeric"
          className={form.weight}
          value={value}
          onChange={(event) => setDraft({ ...draft, [key]: event.target.value })}
        />
      </label>
    )
  }

  return (
    <form className={form.form} onSubmit={submit} aria-label="Proposal settings">
      <div className={form.field}>
        <label htmlFor={weightingId}>Within a sector</label>
        <NativeSelect
          id={weightingId}
          value={weighting}
          onChange={(event) =>
            setDraft({ ...draft, stock_weighting: WEIGHTING_KEYS.find((key) => key === event.target.value) })
          }
        >
          {WEIGHTING_KEYS.map((key) => (
            <option key={key} value={key}>
              {WEIGHTINGS[key]}
            </option>
          ))}
        </NativeSelect>
      </div>
      {percentField('Stock cap, %', stockCap, 'stock_cap')}
      {percentField('Sector cap, %', sectorCap, 'sector_cap')}
      <label className={`${styles.check} ${form.full}`}>
        <input type="checkbox" checked={mixOn} onChange={(event) => setDraft({ ...draft, mix_on: event.target.checked })} />
        <span>Target mix of large, mid and small caps</span>
      </label>
      {mixOn && (
        <>
          {percentField('Large, %', large, 'large')}
          {percentField('Mid, %', mid, 'mid')}
          {percentField('Small, %', small, 'small')}
        </>
      )}
      <div className={form.actions}>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save settings'}
        </Button>
      </div>
      <p className={`${form.hint} ${form.full}`}>
        By company score weighs each name by exp(its composite at the run’s moment); a name without one takes the
        sector’s equal share. A name over the stock cap is held at it and the excess goes to the rest of its sector;
        what a sector cannot place stays unallocated and never moves to another sector. Caps are whole percents: the
        stock cap from 1 to 100 and the sector cap from 5 to 100. A target mix is three whole percents that sum to 100.
      </p>
      <p role="status" className={`${form.hint} ${form.full}`}>
        {save.isSuccess && 'Settings saved. The proposal above uses them.'}
      </p>
      {save.isError && (
        <p role="alert" className={`${form.error} ${form.full}`}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}
