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
  needs_approval: { status: 'error', label: 'Needs approval' },
  missing: { status: 'error', label: 'No login file' },
  unreadable: { status: 'error', label: 'Unreadable' },
  unconfirmed: { status: 'warning', label: 'Not confirmed' },
  never_checked: { status: 'stale', label: 'Never checked' },
}

const NEW_TOKEN =
  'Generate a new Analytics Token on the Upstox developer page, replace the token file on the server, then run the check.'

const UPSTOX_TODO: Partial<Record<ConnectionState, string>> = {
  expiring: NEW_TOKEN,
  expired: NEW_TOKEN,
  rejected: `Upstox refused the token, so it was likely replaced by a newer one or revoked. ${NEW_TOKEN}`,
  missing: 'Put the Analytics Token in the file UPSTOX_ANALYTICS_TOKEN_FILE names on the server, then run the check.',
  unreadable: 'The file does not hold an Analytics Token as Upstox issues it. Replace the token file on the server, then run the check.',
  unconfirmed: 'Upstox did not say whether the token works. The check runs again at 07:00 IST, or run it now.',
  never_checked: "Run the check to read the token's expiry and confirm that Upstox accepts it.",
}

const KEEPS_LAST = 'Holdings keep the last good sync until a new one works.'

const GROWW_TODO: Partial<Record<ConnectionState, string>> = {
  needs_approval: `Groww refused the login. If it asks for approval, approve the API key on the Groww Cloud keys page, then run the sync. A TOTP token needs no approval. ${KEEPS_LAST}`,
  rejected: `Groww refused the login, so the TOTP token or API key was likely revoked or replaced. Put a new one and its secret in their files on the server, then run the sync. ${KEEPS_LAST}`,
  missing: 'Put the Groww TOTP token and its secret in the files GROWW_TOTP_TOKEN_FILE and GROWW_TOTP_SECRET_FILE name on the worker, then run the sync.',
  unreadable: 'The Groww token or secret file cannot be used. Replace it on the server, then run the sync.',
  unconfirmed: `Groww did not answer or sent what the app cannot read. The sync runs again at 08:50 and 16:30 IST on trading days, or run it now. ${KEEPS_LAST}`,
  never_checked: 'Run the sync to log in to Groww and read the holdings in the demat.',
}

export const TODO: Record<Connection['provider'], Partial<Record<ConnectionState, string>>> = {
  upstox: UPSTOX_TODO,
  groww: GROWW_TODO,
}

/** What pressing the connection's button does: the Upstox token check, or the Groww holdings sync. */
export const RUN_LABEL: Record<Connection['provider'], { button: string; noun: string }> = {
  upstox: { button: 'Run check now', noun: 'check' },
  groww: { button: 'Run sync now', noun: 'sync' },
}
