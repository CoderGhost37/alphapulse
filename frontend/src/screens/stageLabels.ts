import type { SectorStage } from '../api/sectors'

export const STAGES: Record<SectorStage, { name: string; rule: string }> = {
  not_started: { name: 'Not started', rule: 'RS trend 1 or below and not rising' },
  starting: { name: 'Starting', rule: 'RS trend 1 or below, but rising' },
  just_started: { name: 'Just started', rule: 'RS trend above 1 and rising, for 8 weeks or fewer' },
  underway: { name: 'Underway', rule: 'RS trend above 1 and rising, for more than 8 weeks' },
  fading: { name: 'Fading', rule: 'RS trend above 1, but not rising' },
}
