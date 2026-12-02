import { useState, type FormEvent } from 'react'
import { useSetTaxProfile, useTaxProfile, type TaxProfile, type TaxProfileIn } from '../api/tax'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { formatInr, formatIstDateTime, formatRate } from '../lib/format'
import styles from './Settings.module.css'
import { financialYear } from './taxLabels'

type Residency = TaxProfile['residency']
type Regime = TaxProfile['regime']
type TextField = Exclude<keyof TaxProfileIn, 'residency' | 'regime' | 'financial_year'>

const RESIDENCY: Record<Residency, string> = { resident: 'Resident', non_resident: 'Non-resident' }
const REGIME: Record<Regime, string> = { new: 'New regime', old: 'Old regime' }

const RATES: readonly { field: TextField; label: string }[] = [
  { field: 'slab_percent', label: 'Slab rate, %' },
  { field: 'surcharge_percent', label: 'Surcharge, %' },
  { field: 'cess_percent', label: 'Cess, %' },
]
const GAINS: readonly { field: TextField; label: string }[] = [
  { field: 'realised_stcg_equity', label: 'Short-term, equity (111A), ₹' },
  { field: 'realised_ltcg_equity', label: 'Long-term, equity (112A), ₹' },
  { field: 'realised_stcg_slab', label: 'Short-term at slab, ₹' },
  { field: 'realised_ltcg_other', label: 'Long-term, other (112), ₹' },
]
const LOSSES: readonly { field: TextField; label: string }[] = [
  { field: 'short_term_loss_carried', label: 'Short-term loss carried, ₹' },
  { field: 'long_term_loss_carried', label: 'Long-term loss carried, ₹' },
]

// Money stays a string, so zero is checked on the text.
const ZERO = /^-?0*(\.0*)?$/

function summary(profile: TaxProfile): string {
  return `${RESIDENCY[profile.residency]} individual, ${REGIME[profile.regime].toLowerCase()}, slab ${formatRate(profile.slab_percent)}, surcharge ${formatRate(profile.surcharge_percent)}, cess ${formatRate(profile.cess_percent)}.`
}

function gainsSummary(profile: TaxProfile): string {
  const gains = GAINS.map(({ field }) => profile[field])
  const losses = LOSSES.map(({ field }) => profile[field])
  const none = (values: string[]) => values.every((value) => ZERO.test(value))
  const realised = none(gains)
    ? `No gains realised in ${financialYear(profile.financial_year)}`
    : `Realised in ${financialYear(profile.financial_year)}: ${GAINS.map(({ field, label }) => `${label.replace(/, ₹$/, '')} ${formatInr(profile[field])}`).join(', ')}`
  const carried = none(losses)
    ? 'no losses carried forward.'
    : `losses carried forward: short-term ${formatInr(profile.short_term_loss_carried)}, long-term ${formatInr(profile.long_term_loss_carried)}.`
  return `${realised}; ${carried}`
}

function toInput(profile: TaxProfile): TaxProfileIn {
  return {
    residency: profile.residency,
    regime: profile.regime,
    financial_year: profile.financial_year,
    slab_percent: profile.slab_percent,
    surcharge_percent: profile.surcharge_percent,
    cess_percent: profile.cess_percent,
    realised_stcg_equity: profile.realised_stcg_equity,
    realised_ltcg_equity: profile.realised_ltcg_equity,
    realised_stcg_slab: profile.realised_stcg_slab,
    realised_ltcg_other: profile.realised_ltcg_other,
    short_term_loss_carried: profile.short_term_loss_carried,
    long_term_loss_carried: profile.long_term_loss_carried,
  }
}

export function TaxProfileCard() {
  const profile = useTaxProfile()
  return (
    <Card
      title="Tax profile"
      description="What the sell preview uses to estimate tax. Gains and losses realised this financial year outside this ledger, and losses carried into it, are set off with each sale’s gains and losses before the yearly ₹1.25 lakh exemption on equity gains."
    >
      {profile.isPending && <LoadingSkeleton shapes={['form']}>Loading the tax profile.</LoadingSkeleton>}
      {profile.isError && (
        <p role="alert" className={styles.error}>
          {profile.error.message}
        </p>
      )}
      {profile.data && <ProfileForm saved={profile.data} />}
    </Card>
  )
}

function ProfileForm({ saved }: { saved: TaxProfile }) {
  const save = useSetTaxProfile()
  const [draft, setDraft] = useState<Partial<TaxProfileIn>>({})
  const value: TaxProfileIn = { ...toInput(saved), ...draft }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate(value, { onSuccess: () => setDraft({}) })
  }

  function textField({ field, label }: { field: TextField; label: string }) {
    return (
      <label key={field} className={styles.field}>
        <span>{label}</span>
        <Input
          inputMode="decimal"
          className={styles.amount}
          value={value[field]}
          onChange={(event) => setDraft({ ...draft, [field]: event.target.value })}
        />
      </label>
    )
  }

  return (
    <>
      <p className={styles.note}>{summary(saved)}</p>
      <p className={styles.note}>{gainsSummary(saved)}</p>
      <p className={styles.hint}>Last changed {formatIstDateTime(saved.updated_at)}.</p>
      <form className={styles.form} onSubmit={submit} aria-label="Tax profile">
        <fieldset className={styles.group}>
          <legend>Who and which regime</legend>
          <label className={styles.field}>
            <span>Residency</span>
            <NativeSelect
              value={value.residency}
              onChange={(event) => setDraft({ ...draft, residency: event.target.value as Residency })}
            >
              {(Object.keys(RESIDENCY) as Residency[]).map((key) => (
                <option key={key} value={key}>
                  {RESIDENCY[key]}
                </option>
              ))}
            </NativeSelect>
          </label>
          <label className={styles.field}>
            <span>Regime</span>
            <NativeSelect value={value.regime} onChange={(event) => setDraft({ ...draft, regime: event.target.value as Regime })}>
              {(Object.keys(REGIME) as Regime[]).map((key) => (
                <option key={key} value={key}>
                  {REGIME[key]}
                </option>
              ))}
            </NativeSelect>
          </label>
          {RATES.map(textField)}
        </fieldset>
        <fieldset className={styles.group}>
          <legend>Gains realised in the financial year</legend>
          <label className={styles.field}>
            <span>Financial year starting</span>
            <Input
              inputMode="numeric"
              className={styles.amount}
              value={String(value.financial_year)}
              onChange={(event) => setDraft({ ...draft, financial_year: Number(event.target.value) })}
            />
          </label>
          {GAINS.map(textField)}
        </fieldset>
        <fieldset className={styles.group}>
          <legend>Losses carried forward</legend>
          {LOSSES.map(textField)}
        </fieldset>
        <p className={`${styles.hint} ${styles.full}`}>
          Percents from 0 to 100 with at most 2 decimal places. Rupees with at most 2 decimal places; a net loss in the
          year is negative, a loss carried forward is not. Enter only losses from returns filed by the due date and
          within their eight years: the preview counts every rupee entered here.
        </p>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={save.isPending}>
            {save.isPending ? 'Saving…' : 'Save profile'}
          </Button>
        </div>
        <p role="status" className={`${styles.hint} ${styles.full}`}>
          {save.isSuccess && 'Tax profile saved.'}
        </p>
        {save.isError && (
          <p role="alert" className={`${styles.error} ${styles.full}`}>
            {save.error.message}
          </p>
        )}
      </form>
    </>
  )
}
