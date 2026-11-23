import type { AccountKind } from '../api/ledger'

/** `Groww demat, Main` or `Test AMC folio 123/45`. */
export function accountName(account: { kind: AccountKind; institution: string; number: string }): string {
  return account.kind === 'demat'
    ? `${account.institution} demat, ${account.number}`
    : `${account.institution} folio ${account.number}`
}
