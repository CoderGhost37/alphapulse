import Big from 'big.js'
import type { AccountKind } from '../api/ledger'

/** `Groww demat, Main` or `Test AMC folio 123/45`. */
export function accountName(account: { kind: AccountKind; institution: string; number: string }): string {
  return account.kind === 'demat'
    ? `${account.institution} demat, ${account.number}`
    : `${account.institution} folio ${account.number}`
}

const DECIMAL = /^\d+(\.\d+)?$/

/** Quantity × price rounded half to even to 4 places, as the api stores it, or null until both are plain decimals. */
export function amountOf(quantity: string, price: string): string | null {
  if (!DECIMAL.test(quantity.trim()) || !DECIMAL.test(price.trim())) return null
  return new Big(quantity.trim()).times(new Big(price.trim())).round(4, Big.roundHalfEven).toFixed(4)
}
