import type { Bucket } from '../api/screen'

export const BUCKETS: Record<Bucket, string> = {
  large: 'Large cap',
  mid: 'Mid cap',
  small: 'Small cap',
  not_in_list: 'Not in AMFI list',
  not_loaded: 'No AMFI list',
}
