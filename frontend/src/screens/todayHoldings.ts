import Big from 'big.js'
import type { Holding } from '../api/holdings'

/** A holding with units left; a sold-out one is listed on Holdings but not held. */
export function isHeld(holding: Holding): boolean {
  return new Big(holding.quantity).gt(0)
}

export function holdingLabel(holding: Holding): string {
  return holding.symbol ?? holding.name
}
