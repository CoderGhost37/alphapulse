import { useId, useMemo, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  useCreateRule,
  useDeleteRule,
  useReplaceRule,
  useRuleEvents,
  useRules,
  type ConditionSpec,
  type Rule,
  type RuleCondition,
  type RuleEvent,
  type RuleInput,
  type RuleScope,
  type RuleSubject,
} from '../api/rules'
import { useWatchable, type Watchable } from '../api/watchlist'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatInr, formatIstDate, formatIstDateTime } from '../lib/format'
import { ArrivesWith } from './ArrivesWith'
import {
  BOOK_NAMES,
  PHASE_HINTS,
  PHASE_NAMES,
  SCOPE_NAMES,
  comparisonText,
  describeCondition,
  describeScope,
  evidenceCalculation,
} from './ruleLabels'
import styles from './RulesScreen.module.css'

const SEARCH_LIMIT = 8
const SCOPES: readonly RuleScope[] = ['instrument', 'watchlist', 'holdings', 'candidates']
const NEXT = [
  { item: 21, what: 'the Grok Bot channel for the suggestions these events bring, which Telegram already copies' },
  { item: 22, what: 'labelled presets, the suggestions journal and the position-size calculator' },
  { item: 26, what: 'live rules from the feed, with stop and trailing-stop rules (item 28)' },
]

type Show = (calculation: Calculation) => void

function subjectLabel(subject: { symbol: string | null; name: string }): string {
  return subject.symbol ?? subject.name
}

interface Draft {
  name: string
  condition: RuleCondition
  parameters: Record<string, string>
  scope: RuleScope
  instrument: { isin: string; label: string } | null
  book: 'long_term' | 'short_term'
  cooldown: string
  stop: string
  enabled: boolean
}

function defaults(spec: ConditionSpec): Record<string, string> {
  return Object.fromEntries(spec.parameters.map((p) => [p.name, p.default ?? (p.choices[0] ?? '')]))
}

function emptyDraft(spec: ConditionSpec): Draft {
  return {
    name: '',
    condition: spec.kind,
    parameters: defaults(spec),
    scope: 'instrument',
    instrument: null,
    book: 'long_term',
    cooldown: '0',
    stop: '',
    enabled: true,
  }
}

function draftOf(rule: Rule): Draft {
  return {
    name: rule.name,
    condition: rule.condition,
    parameters: Object.fromEntries(Object.entries(rule.parameters).map(([key, value]) => [key, String(value)])),
    scope: rule.scope,
    instrument: rule.isin ? { isin: rule.isin, label: rule.symbol ?? rule.instrument_name ?? rule.isin } : null,
    book: rule.book,
    cooldown: String(rule.cooldown_sessions),
    stop: rule.stop ?? '',
    enabled: rule.enabled,
  }
}

function bodyOf(draft: Draft, spec: ConditionSpec): RuleInput {
  const condition: Record<string, string | number> = { kind: draft.condition }
  for (const parameter of spec.parameters) {
    const value = draft.parameters[parameter.name] ?? ''
    if (value === '' && parameter.default !== null) continue
    condition[parameter.name] = parameter.kind === 'integer' ? Number(value) : value
  }
  return {
    name: draft.name,
    // The server validates the parameters against the condition's own model.
    condition: condition as unknown as RuleInput['condition'],
    scope: draft.scope,
    isin: draft.scope === 'instrument' ? (draft.instrument?.isin ?? null) : null,
    book: draft.book,
    cooldown_sessions: Number(draft.cooldown || '0'),
    stop: draft.stop.trim() === '' ? null : draft.stop.trim(),
    enabled: draft.enabled,
  }
}

function bodyOfRule(rule: Rule, enabled: boolean): RuleInput {
  return {
    name: rule.name,
    condition: { kind: rule.condition, ...rule.parameters } as unknown as RuleInput['condition'],
    scope: rule.scope,
    isin: rule.isin,
    book: rule.book,
    cooldown_sessions: rule.cooldown_sessions,
    stop: rule.stop,
    enabled,
  }
}

function InstrumentPicker({ chosen, onChoose }: { chosen: Draft['instrument']; onChoose: (item: Watchable) => void }) {
  const [query, setQuery] = useState('')
  const wanted = query.trim().toLowerCase()
  const instruments = useWatchable(wanted !== '')
  const searchId = useId()
  const matches = useMemo(() => {
    if (!wanted || !instruments.data) return []
    return instruments.data.filter(
      (item) => item.has_bars && ((item.symbol ?? '').toLowerCase().includes(wanted) || item.name.toLowerCase().includes(wanted)),
    )
  }, [instruments.data, wanted])
  return (
    <div className={styles.field}>
      <label htmlFor={searchId} className={styles.label}>
        Instrument
      </label>
      <Input
        id={searchId}
        type="search"
        className={styles.input}
        value={query}
        autoComplete="off"
        placeholder={chosen ? chosen.label : 'Symbol or name'}
        onChange={(event) => setQuery(event.target.value)}
      />
      {wanted && instruments.isLoading && <LoadingSkeleton shapes={['list']}>Finding instruments.</LoadingSkeleton>}
      {wanted && instruments.data && (
        <ul className={styles.results} aria-label="Matching instruments">
          {matches.length === 0 && <li className={styles.hint}>No instrument with stored daily bars matches.</li>}
          {matches.slice(0, SEARCH_LIMIT).map((item) => (
            <li key={item.isin}>
              <button
                type="button"
                className={styles.result}
                aria-pressed={chosen?.isin === item.isin}
                onClick={() => {
                  onChoose(item)
                  setQuery('')
                }}
              >
                <span>{item.name}</span>
                <span className={styles.codes}>{item.symbol ?? item.isin}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className={styles.hint} aria-live="polite">
        {chosen ? `Watching ${chosen.label}.` : 'Pick an instrument with stored daily bars.'}
      </p>
    </div>
  )
}

function RuleForm({
  specs,
  editing,
  onDone,
}: {
  specs: readonly ConditionSpec[]
  editing: Rule | null
  onDone: () => void
}) {
  const first = specs[0]
  const [draft, setDraft] = useState<Draft>(() => (editing ? draftOf(editing) : emptyDraft(first)))
  const create = useCreateRule()
  const replace = useReplaceRule()
  const save = editing ? replace : create
  const [saved, setSaved] = useState('')
  const ids = { name: useId(), condition: useId(), scope: useId(), book: useId(), cooldown: useId(), stop: useId(), enabled: useId() }
  const paramId = useId()
  const spec = specs.find((item) => item.kind === draft.condition) ?? first
  const set = (changes: Partial<Draft>) => setDraft((current) => ({ ...current, ...changes }))

  function submit(event: FormEvent) {
    event.preventDefault()
    const body = bodyOf(draft, spec)
    const done = {
      onSuccess: () => {
        setSaved(`${draft.name.trim()} is saved. The rules job evaluates it after the evening's daily bars.`)
        if (!editing) setDraft(emptyDraft(first))
        onDone()
      },
    }
    if (editing) replace.mutate({ id: editing.id, body }, done)
    else create.mutate(body, done)
  }

  return (
    <Card
      title={editing ? `Edit ${editing.name}` : 'Add a rule'}
      description="A rule watches daily closes and fires once each time its condition occurs, then waits for the condition to clear. Saving a change starts it again from today. Nothing places an order: a fired rule leaves an event for you to read."
    >
      <form className={styles.form} onSubmit={submit}>
        <div className={styles.row}>
          <div className={`${styles.field} ${styles.grow}`}>
            <label htmlFor={ids.name} className={styles.label}>
              Name
            </label>
            <Input id={ids.name} className={styles.input} value={draft.name} maxLength={120} onChange={(e) => set({ name: e.target.value })} />
          </div>
          <div className={styles.field}>
            <label htmlFor={ids.condition} className={styles.label}>
              Condition
            </label>
            <NativeSelect
              id={ids.condition}
              className={styles.select}
              value={draft.condition}
              onChange={(e) => {
                const next = specs.find((item) => item.kind === e.target.value) ?? first
                set({ condition: next.kind, parameters: defaults(next) })
              }}
            >
              {specs.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>
        <p className={styles.hint}>{spec.description}</p>
        <fieldset className={styles.fieldset}>
          <legend className={styles.label}>Parameters</legend>
          <div className={styles.row}>
            {spec.parameters.map((parameter) => {
              const id = `${paramId}-${parameter.name}`
              const value = draft.parameters[parameter.name] ?? ''
              const change = (next: string) => set({ parameters: { ...draft.parameters, [parameter.name]: next } })
              return (
                <div key={parameter.name} className={styles.field}>
                  <label htmlFor={id} className={styles.label}>
                    {parameter.title}
                  </label>
                  {parameter.kind === 'choice' ? (
                    <NativeSelect id={id} className={styles.select} value={value} onChange={(e) => change(e.target.value)}>
                      {parameter.choices.map((choice) => (
                        <option key={choice} value={choice}>
                          {choice}
                        </option>
                      ))}
                    </NativeSelect>
                  ) : (
                    <Input
                      id={id}
                      className={styles.input}
                      inputMode={parameter.kind === 'integer' ? 'numeric' : 'decimal'}
                      value={value}
                      onChange={(e) => change(e.target.value)}
                    />
                  )}
                </div>
              )
            })}
          </div>
        </fieldset>
        <div className={styles.row}>
          <div className={styles.field}>
            <label htmlFor={ids.scope} className={styles.label}>
              Watches
            </label>
            <NativeSelect id={ids.scope} className={styles.select} value={draft.scope} onChange={(e) => set({ scope: e.target.value as RuleScope })}>
              {SCOPES.map((scope) => (
                <option key={scope} value={scope}>
                  {SCOPE_NAMES[scope]}
                </option>
              ))}
            </NativeSelect>
          </div>
          <div className={styles.field}>
            <label htmlFor={ids.book} className={styles.label}>
              Book
            </label>
            <NativeSelect id={ids.book} className={styles.select} value={draft.book} onChange={(e) => set({ book: e.target.value as Draft['book'] })}>
              <option value="long_term">Long-term</option>
              <option value="short_term">Short-term</option>
            </NativeSelect>
          </div>
          <div className={styles.field}>
            <label htmlFor={ids.cooldown} className={styles.label}>
              Cooldown, sessions
            </label>
            <Input id={ids.cooldown} className={styles.input} inputMode="numeric" value={draft.cooldown} onChange={(e) => set({ cooldown: e.target.value })} />
          </div>
          {draft.scope === 'instrument' && (
            <div className={styles.field}>
              <label htmlFor={ids.stop} className={styles.label}>
                Stop, ₹ <span className={styles.muted}>(needed for short-term)</span>
              </label>
              <Input id={ids.stop} className={styles.input} inputMode="decimal" value={draft.stop} onChange={(e) => set({ stop: e.target.value })} />
            </div>
          )}
        </div>
        {draft.scope === 'instrument' && (
          <InstrumentPicker chosen={draft.instrument} onChoose={(item) => set({ instrument: { isin: item.isin, label: item.symbol ?? item.name } })} />
        )}
        <label htmlFor={ids.enabled} className={styles.check}>
          <input id={ids.enabled} type="checkbox" checked={draft.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          Switched on
        </label>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={save.isPending}>
            {save.isPending ? 'Saving…' : editing ? 'Save changes' : 'Add rule'}
          </Button>
          {editing && (
            <Button variant="ghost" onClick={onDone}>
              Cancel
            </Button>
          )}
        </div>
        {save.error && (
          <p role="alert" className={styles.error}>
            {save.error.message}
          </p>
        )}
        <p role="status" className={styles.saved}>
          {saved}
        </p>
      </form>
    </Card>
  )
}

function subjectColumns(rule: Rule, show: Show): readonly Column<RuleSubject>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      cell: (subject) => (
        <Link to={`/dossier/${subject.isin}`} className={styles.link}>
          {subjectLabel(subject)}
        </Link>
      ),
    },
    {
      id: 'phase',
      header: 'State',
      cell: (subject) => (
        <span className={styles.phase} data-phase={subject.phase} title={PHASE_HINTS[subject.phase]}>
          {PHASE_NAMES[subject.phase]}
          {subject.suppressed > 0 ? `, ${subject.suppressed} held back by the cooldown` : ''}
        </span>
      ),
    },
    {
      id: 'fired',
      header: 'Last fired',
      cell: (subject) => (subject.fired_on ? formatIstDate(subject.fired_on) : 'Not since saved'),
    },
    {
      id: 'latest',
      header: 'Latest close',
      cell: (subject) => {
        const latest = subject.latest
        if (!latest) return <span className={styles.muted}>{subject.latest_reason ?? 'Not read yet'}</span>
        return (
          <button
            type="button"
            className={styles.figure}
            onClick={() => show(evidenceCalculation(latest, rule.name, subjectLabel(subject)))}
            aria-label={`${rule.name} for ${subjectLabel(subject)} on ${formatIstDate(latest.day)}, how was this calculated`}
          >
            {formatIstDate(latest.day)}: {comparisonText(latest)}
          </button>
        )
      },
    },
  ]
}

function RuleCard({ rule, specs, show, onEdit }: { rule: Rule; specs: readonly ConditionSpec[]; show: Show; onEdit: () => void }) {
  const replace = useReplaceRule()
  const remove = useDeleteRule()
  const columns = useMemo(() => subjectColumns(rule, show), [rule, show])
  const spec = specs.find((item) => item.kind === rule.condition)
  const error = replace.error ?? remove.error
  return (
    <Card
      title={`${rule.name}${rule.enabled ? '' : ' (off)'}`}
      description={describeCondition(spec, rule.parameters)}
      actions={
        <div className={styles.actions}>
          <Button variant="ghost" disabled={replace.isPending} onClick={() => replace.mutate({ id: rule.id, body: bodyOfRule(rule, !rule.enabled) })}>
            {rule.enabled ? 'Switch off' : 'Switch on'}
          </Button>
          <Button variant="ghost" onClick={onEdit}>
            Edit
          </Button>
          <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(rule.id)} aria-label={`Delete ${rule.name}`}>
            Delete
          </Button>
        </div>
      }
    >
      <dl className={styles.facts}>
        <div>
          <dt>Watches</dt>
          <dd>{describeScope(rule)}</dd>
        </div>
        <div>
          <dt>Book</dt>
          <dd>{BOOK_NAMES[rule.book]}</dd>
        </div>
        <div>
          <dt>Cooldown</dt>
          <dd>{rule.cooldown_sessions === 0 ? 'None' : `${rule.cooldown_sessions} sessions after firing`}</dd>
        </div>
        {rule.stop && (
          <div>
            <dt>Stop</dt>
            <dd>{formatInr(rule.stop)}</dd>
          </div>
        )}
        <div>
          <dt>Version</dt>
          <dd>
            {rule.version}, saved {formatIstDateTime(rule.version_from)}
          </dd>
        </div>
      </dl>
      {error && (
        <p role="alert" className={styles.error}>
          {error.message}
        </p>
      )}
      {rule.enabled && (
        <DataTable
          caption={`Names ${rule.name} watches`}
          columns={columns}
          rows={rule.subjects}
          rowKey={(subject) => subject.isin}
          stacked
          empty={<p className={styles.hint}>Not evaluated since it was saved. The rules job runs at 16:30 and 17:30 IST on trading days.</p>}
        />
      )}
    </Card>
  )
}

function eventColumns(show: Show): readonly Column<RuleEvent>[] {
  return [
    { id: 'session', header: 'Session', cell: (event) => formatIstDate(event.session) },
    {
      id: 'name',
      header: 'Name',
      cell: (event) => (
        <Link to={`/dossier/${event.isin}`} className={styles.link}>
          {subjectLabel(event)}
        </Link>
      ),
    },
    { id: 'rule', header: 'Rule', cell: (event) => event.rule.name },
    {
      id: 'what',
      header: 'What it saw',
      cell: (event) => (
        <button
          type="button"
          className={styles.figure}
          onClick={() => show(evidenceCalculation(event.evidence, event.rule.name, subjectLabel(event)))}
          aria-label={`${event.rule.name} fired for ${subjectLabel(event)} on ${formatIstDate(event.session)}, how was this calculated`}
        >
          {comparisonText(event.evidence)}
        </button>
      ),
    },
  ]
}

export function RulesScreen() {
  const rules = useRules()
  const events = useRuleEvents()
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  const [editing, setEditing] = useState<Rule | null>(null)
  const eventTable = useMemo(() => eventColumns(setCalculation), [])
  const data = rules.data

  return (
    <Page>
      <PageHeader
        title="Rules"
        description="Your rules, read at the end of each trading day on the stored daily bars of every name they watch, and the events they fired. Every reading opens its working."
      />
      {rules.isPending && <LoadingSkeleton shapes={['form', 'list']}>Loading the rules.</LoadingSkeleton>}
      {rules.isError && (
        <p role="alert" className={styles.error}>
          {rules.error.message}
        </p>
      )}
      {data && (
        <>
          <Card title={events.data ? `Events (${events.data.length})` : 'Events'} description="Each session a rule fired for a name, newest first, with the inputs it saw.">
            {events.isError && (
              <p role="alert" className={styles.error}>
                {events.error.message}
              </p>
            )}
            {events.isPending && <LoadingSkeleton shapes={['table']}>Loading rule events.</LoadingSkeleton>}
            {events.data && (
              <DataTable
                caption="Rule events"
                columns={eventTable}
                rows={events.data}
                rowKey={(event) => String(event.id)}
                stacked
                empty={<p className={styles.hint}>No rule has fired yet.</p>}
              />
            )}
          </Card>
          {data.rules.length === 0 && (
            <Card title="No rules yet">
              <p className={styles.hint}>Add one below. Nothing is watched until you do.</p>
            </Card>
          )}
          {data.rules.map((rule) => (
            <RuleCard key={rule.id} rule={rule} specs={data.conditions} show={setCalculation} onEdit={() => setEditing(rule)} />
          ))}
          <RuleForm key={editing?.id ?? 'new'} specs={data.conditions} editing={editing} onDone={() => setEditing(null)} />
          <Card title="Still to come" description="Rules here are end of day only.">
            <ArrivesWith arrives={NEXT} />
          </Card>
        </>
      )}
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
    </Page>
  )
}
