import type { Connection, ConnectionState } from '../api/system'
import type { Status } from '../components/StatusBadge'

export const PROVIDERS: Record<Connection['provider'], string> = {
  upstox: 'Upstox',
  groww: 'Groww',
}

export const STATES: Record<ConnectionState, { status: Status; label: string }> = {
  ok: { status: 'ok', label: 'Working' },
  expiring: { status: 'warning', label: 'Expiring soon' },
  expired: { status: 'error', label: 'Expired' },
  rejected: { status: 'error', label: 'Refused' },
  missing: { status: 'error', label: 'No token file' },
  unreadable: { status: 'error', label: 'Unreadable' },
  unconfirmed: { status: 'warning', label: 'Not confirmed' },
  never_checked: { status: 'stale', label: 'Never checked' },
  not_built: { status: 'estimated', label: 'Not built' },
}

const NEW_TOKEN =
  'Generate a new Analytics Token on the Upstox developer page, replace the token file on the server, then run the check.'

export const UPSTOX_TODO: Partial<Record<ConnectionState, string>> = {
  expiring: NEW_TOKEN,
  expired: NEW_TOKEN,
  rejected: `Upstox refused the token, so it was likely replaced by a newer one or revoked. ${NEW_TOKEN}`,
  missing: 'Put the Analytics Token in the file UPSTOX_ANALYTICS_TOKEN_FILE names on the server, then run the check.',
  unreadable: 'The file does not hold an Analytics Token as Upstox issues it. Replace the token file on the server, then run the check.',
  unconfirmed: 'Upstox did not say whether the token works. The check runs again at 07:00 IST, or run it now.',
  never_checked: "Run the check to read the token's expiry and confirm that Upstox accepts it.",
}
