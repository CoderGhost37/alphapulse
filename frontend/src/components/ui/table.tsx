// Adapted from https://ui.shadcn.com/r/styles/new-york-v4/table.json.
import type { ComponentProps } from 'react'
import styles from '../DataTable.module.css'

type TableProps = ComponentProps<'table'> & {
  containerProps?: ComponentProps<'div'>
}

export function Table({ className, containerProps, ...props }: TableProps) {
  const { className: containerClassName, ...containerRest } = containerProps ?? {}
  return (
    <div
      data-slot="table-container"
      className={`${styles.scroll} ${containerClassName ?? ''}`}
      {...containerRest}
    >
      <table data-slot="table" className={`${styles.table} ${className ?? ''}`} {...props} />
    </div>
  )
}

export function TableHeader(props: ComponentProps<'thead'>) {
  return <thead data-slot="table-header" {...props} />
}

export function TableBody(props: ComponentProps<'tbody'>) {
  return <tbody data-slot="table-body" {...props} />
}

export function TableRow(props: ComponentProps<'tr'>) {
  return <tr data-slot="table-row" {...props} />
}

export function TableHead(props: ComponentProps<'th'>) {
  return <th data-slot="table-head" {...props} />
}

export function TableCell(props: ComponentProps<'td'>) {
  return <td data-slot="table-cell" {...props} />
}

export function TableCaption({ className, ...props }: ComponentProps<'caption'>) {
  return <caption data-slot="table-caption" className={className} {...props} />
}
