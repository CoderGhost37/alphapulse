import { useId, useState, type FormEvent } from 'react'
import { useClearExitLoad, useExitLoad, useSetExitLoad, type ExitLoadSchedule, type ExitLoadUnit } from '../api/exitLoads'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { formatIstDate, formatIstDateTime, formatRate } from '../lib/format'
import { period, UNIT_WORDS } from './exitLoadLabels'
import funds from './FundsScreen.module.css'
import styles from './Ledger.module.css'

const MAX_TIERS = 12
const NOTE_LENGTH = 500

interface TierDraft {
  key: number
  within: string
  load: string
}

interface Draft {
  unit: ExitLoadUnit
  tiers: TierDraft[]
  url: string
  checkedOn: string
  note: string
}

function today(): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date())
}

function draftOf(schedule: ExitLoadSchedule | null): Draft {
  if (schedule === null) {
    return { unit: 'days', tiers: [{ key: 0, within: '', load: '' }], url: '', checkedOn: today(), note: '' }
  }
  return {
    unit: schedule.unit,
    tiers: schedule.tiers.map((tier, index) => ({ key: index, within: String(tier.within), load: tier.load_percent })),
    url: schedule.document_url,
    checkedOn: today(),
    note: schedule.note ?? '',
  }
}

/** The tiers as a list: what is charged within each period, then nil. */
export function TierList({ schedule }: { schedule: ExitLoadSchedule }) {
  const last = schedule.tiers[schedule.tiers.length - 1]
  return (
    <ul className={funds.tiers} aria-label="Exit load tiers">
      {schedule.tiers.map((tier) => (
        <li key={tier.within}>
          {formatRate(tier.load_percent)} if redeemed within {period(tier.within, schedule.unit)} of allotment
        </li>
      ))}
      {last && <li>Nil after {period(last.within, schedule.unit)}</li>}
    </ul>
  )
}

function ScheduleForm({ code, schedule, onDone }: { code: number; schedule: ExitLoadSchedule | null; onDone: () => void }) {
  const save = useSetExitLoad()
  const [draft, setDraft] = useState<Draft>(() => draftOf(schedule))
  const [nextKey, setNextKey] = useState(draft.tiers.length)
  const ids = { unit: useId(), url: useId(), checked: useId(), note: useId(), hint: useId() }
  const set = (patch: Partial<Draft>) => setDraft((current) => ({ ...current, ...patch }))
  const setTier = (key: number, patch: Partial<TierDraft>) =>
    set({ tiers: draft.tiers.map((tier) => (tier.key === key ? { ...tier, ...patch } : tier)) })
  const word = UNIT_WORDS[draft.unit][1]

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate(
      {
        code,
        body: {
          unit: draft.unit,
          tiers: draft.tiers.map((tier) => ({ within: Number(tier.within.trim()), load_percent: tier.load.trim() })),
          document_url: draft.url.trim(),
          checked_on: draft.checkedOn,
          note: draft.note.trim() || null,
        },
      },
      { onSuccess: onDone },
    )
  }

  const complete = draft.tiers.every((tier) => /^\d+$/.test(tier.within.trim()) && /^\d+(\.\d+)?$/.test(tier.load.trim())) && draft.url.trim() !== '' && draft.checkedOn !== ''
  return (
    <form className={styles.form} onSubmit={submit} aria-label="Exit load schedule">
      <p id={ids.hint} className={styles.hint}>
        Type it from the scheme document (the SID or KIM), shortest period first. Each tier is what units redeemed within that period
        of their allotment pay; there is no load after the last. The last day of a period counts as within it.
      </p>
      <div className={styles.field}>
        <label htmlFor={ids.unit} className={styles.label}>
          Periods in
        </label>
        <NativeSelect id={ids.unit} className={styles.select} value={draft.unit} onChange={(event) => set({ unit: event.target.value as ExitLoadUnit })}>
          <option value="days">Days</option>
          <option value="months">Calendar months</option>
        </NativeSelect>
      </div>
      <fieldset className={styles.fieldset}>
        <legend className={styles.label}>Tiers</legend>
        {draft.tiers.map((tier, index) => (
          <div key={tier.key} className={styles.row}>
            <label className={`${styles.field} ${styles.grow}`}>
              <span className={styles.label}>
                Tier {index + 1}: within ({word})
              </span>
              <Input className={styles.input} inputMode="numeric" value={tier.within} onChange={(event) => setTier(tier.key, { within: event.target.value })} />
            </label>
            <label className={`${styles.field} ${styles.grow}`}>
              <span className={styles.label}>Tier {index + 1}: load (%)</span>
              <Input className={styles.input} inputMode="decimal" value={tier.load} onChange={(event) => setTier(tier.key, { load: event.target.value })} />
            </label>
            {draft.tiers.length > 1 && (
              <div className={styles.actions}>
                <Button variant="ghost" onClick={() => set({ tiers: draft.tiers.filter((item) => item.key !== tier.key) })} aria-label={`Remove tier ${index + 1}`}>
                  Remove
                </Button>
              </div>
            )}
          </div>
        ))}
        {draft.tiers.length < MAX_TIERS && (
          <div className={styles.actions}>
            <Button
              variant="ghost"
              onClick={() => {
                set({ tiers: [...draft.tiers, { key: nextKey, within: '', load: '' }] })
                setNextKey(nextKey + 1)
              }}
            >
              Add tier
            </Button>
          </div>
        )}
      </fieldset>
      <div className={styles.field}>
        <label htmlFor={ids.url} className={styles.label}>
          Scheme document link
        </label>
        <Input id={ids.url} type="url" className={styles.input} value={draft.url} placeholder="https://" onChange={(event) => set({ url: event.target.value })} />
      </div>
      <div className={styles.field}>
        <label htmlFor={ids.checked} className={styles.label}>
          Checked against the document on
        </label>
        <Input id={ids.checked} type="date" className={styles.input} value={draft.checkedOn} max={today()} onChange={(event) => set({ checkedOn: event.target.value })} />
      </div>
      <div className={styles.field}>
        <label htmlFor={ids.note} className={styles.label}>
          Note (optional)
        </label>
        <Input id={ids.note} className={styles.input} value={draft.note} maxLength={NOTE_LENGTH} onChange={(event) => set({ note: event.target.value })} />
        <p className={styles.hint}>Such as a free-units rule (“10% of units free each year”). It is shown with the load, never computed.</p>
      </div>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={save.isPending || !complete}>
          Save exit load
        </Button>
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
      {save.error && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}

function ClearButton({ code }: { code: number }) {
  const clear = useClearExitLoad()
  const [asking, setAsking] = useState(false)
  return (
    <>
      {asking ? (
        <span className={styles.actions}>
          <Button variant="primary" disabled={clear.isPending} onClick={() => clear.mutate(code)}>
            Confirm clear
          </Button>
          <Button variant="ghost" onClick={() => setAsking(false)}>
            Keep
          </Button>
        </span>
      ) : (
        <Button variant="ghost" onClick={() => setAsking(true)}>
          Clear
        </Button>
      )}
      {clear.error && (
        <p role="alert" className={styles.error}>
          {clear.error.message}
        </p>
      )}
    </>
  )
}

/** The scheme sheet's Exit load card: what is entered, with its document, or a form to enter it. */
export function ExitLoadSection({ code }: { code: number }) {
  const found = useExitLoad(code)
  const [editing, setEditing] = useState(false)
  const schedule = found.data?.schedule ?? null
  return (
    <section aria-labelledby="fund-exit-load" className={funds.section}>
      <h3 id="fund-exit-load" className={funds.heading}>
        Exit load
      </h3>
      {found.isPending && <LoadingSkeleton shapes={['table']}>Loading the exit load.</LoadingSkeleton>}
      {found.isError && (
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
      )}
      {found.data && editing && <ScheduleForm code={code} schedule={schedule} onDone={() => setEditing(false)} />}
      {found.data && !editing && schedule === null && (
        <>
          <p className={styles.hint}>{found.data.not_entered}</p>
          <div className={styles.actions}>
            <Button variant="primary" onClick={() => setEditing(true)}>
              Enter exit load
            </Button>
          </div>
        </>
      )}
      {found.data && !editing && schedule !== null && (
        <>
          <TierList schedule={schedule} />
          {schedule.note && <p className={funds.warning}>Note: {schedule.note} Shown, not computed: the load in the sell preview is without it.</p>}
          <p className={styles.hint}>
            From{' '}
            <a href={schedule.document_url} className={styles.link} target="_blank" rel="noreferrer noopener">
              the scheme document
            </a>
            , checked on {formatIstDate(schedule.checked_on)}
            {schedule.updated_at ? `, entered ${formatIstDateTime(schedule.updated_at)}` : ''}. Applies to this AMFI code only; another
            plan or option of the scheme has its own.
          </p>
          <div className={styles.actions}>
            <Button variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
            <ClearButton code={code} />
          </div>
        </>
      )}
    </section>
  )
}
