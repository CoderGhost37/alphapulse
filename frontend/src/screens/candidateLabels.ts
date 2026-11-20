import type { BoardState } from '../api/candidates'

export const STATE_NAMES: Record<BoardState, string> = {
  screened: 'Screened',
  researching: 'Researching',
  candidate: 'Candidate',
  watchlist: 'Watchlist',
  rejected: 'Rejected',
}
