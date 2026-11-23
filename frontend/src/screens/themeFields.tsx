import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { useId } from 'react'
import { useThemes, type ThemeDetails } from '../api/themes'
import { DIRECTION, DRIVER, GEOGRAPHY, HORIZON, STAGE, STRENGTHS, dayAfter, strengthOption } from './themeLabels'
import styles from './ThemesScreen.module.css'

export function Select<Value extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: Value
  options: Record<Value, string>
  onChange: (value: Value) => void
}) {
  return (
    <label className={styles.field}>
      <span>{label}</span>
      <NativeSelect value={value} onChange={(event) => onChange(event.target.value as Value)}>
        {(Object.entries(options) as [Value, string][]).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </NativeSelect>
    </label>
  )
}

export function DetailsFields({ value, onChange }: { value: ThemeDetails; onChange: (value: ThemeDetails) => void }) {
  return (
    <>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Title</span>
        <Input
          type="text"
          maxLength={200}
          value={value.title}
          onChange={(event) => onChange({ ...value, title: event.target.value })}
        />
      </label>
      <Select label="Driver" value={value.driver} options={DRIVER} onChange={(driver) => onChange({ ...value, driver })} />
      <Select
        label="Geography"
        value={value.geography}
        options={GEOGRAPHY}
        onChange={(geography) => onChange({ ...value, geography })}
      />
      <Select
        label="Direction"
        value={value.direction}
        options={DIRECTION}
        onChange={(direction) => onChange({ ...value, direction })}
      />
      <Select label="Horizon" value={value.horizon} options={HORIZON} onChange={(horizon) => onChange({ ...value, horizon })} />
      <Select label="Stage" value={value.stage} options={STAGE} onChange={(stage) => onChange({ ...value, stage })} />
    </>
  )
}

export function ReviewFields({
  strength,
  reviewBy,
  onStrength,
  onReviewBy,
}: {
  strength: number
  reviewBy: string
  onStrength: (value: number) => void
  onReviewBy: (value: string) => void
}) {
  const id = useId()
  // The API's IST day, so the earliest choice matches what it accepts.
  const today = useThemes().data?.today
  return (
    <>
      <label className={styles.field}>
        <span>Strength</span>
        <NativeSelect value={strength} onChange={(event) => onStrength(Number(event.target.value))}>
          {STRENGTHS.map((value) => (
            <option key={value} value={value}>
              {strengthOption(value)}
            </option>
          ))}
        </NativeSelect>
      </label>
      <div className={styles.field}>
        <label htmlFor={id}>Review by (optional)</label>
        <Input
          id={id}
          type="date"
          value={reviewBy}
          min={today === undefined ? undefined : dayAfter(today)}
          aria-describedby={`${id}-hint`}
          onChange={(event) => onReviewBy(event.target.value)}
        />
        <span id={`${id}-hint`} className={styles.hint}>
          A day after today in India. Left empty, three months from today.
        </span>
      </div>
    </>
  )
}

