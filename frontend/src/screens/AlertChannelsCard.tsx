import { useAlertChannels, useSetAlertChannels, type AlertChannels, type AlertType } from '../api/suggestions'
import { Card } from '../components/Card'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table'
import styles from './Settings.module.css'

const ALERT_NAMES: Record<AlertType, string> = {
  stop_met: 'Stop met: Today sells a holding whose trend turned down',
  drop_out_risk: 'Near the exit: a holding nearing the sell rank or the edge of the pool',
  big_move: 'Big move: a holding 8% or more from the previous close during the session',
  buy_blocked: 'Strong buy waiting: a top buy with no slot, and the fresh money it needs',
}

type Channel = 'telegram' | 'grok_bot'
const CHANNELS: readonly { channel: Channel; label: string }[] = [
  { channel: 'telegram', label: 'Telegram' },
  { channel: 'grok_bot', label: 'Grok Bot' },
]

export function AlertChannelsCard() {
  const channels = useAlertChannels()
  const save = useSetAlertChannels()
  const toggle = (row: AlertChannels, channel: Channel, on: boolean) => save.mutate({ alert: row.alert, [channel]: on })
  return (
    <Card
      title="Alert channels"
      description="Every alert is written to Alerts. Choose which also reach Telegram and Grok Bot. Grok Bot gets a stop met or a big move at once, and the others together in one digest at 4 pm. A channel not set up on the server sends nothing."
    >
      {channels.isPending && <LoadingSkeleton shapes={['form']}>Loading the alert channels.</LoadingSkeleton>}
      {channels.isError && (
        <p role="alert" className={styles.error}>
          {channels.error.message}
        </p>
      )}
      {channels.data && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Alert</TableHead>
              {CHANNELS.map(({ channel, label }) => (
                <TableHead key={channel}>{label}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {channels.data.map((row) => (
              <TableRow key={row.alert}>
                <TableCell>{ALERT_NAMES[row.alert]}</TableCell>
                {CHANNELS.map(({ channel, label }) => (
                  <TableCell key={channel}>
                    <input
                      type="checkbox"
                      aria-label={`${label}: ${ALERT_NAMES[row.alert]}`}
                      checked={row[channel]}
                      disabled={save.isPending}
                      onChange={(event) => toggle(row, channel, event.target.checked)}
                    />
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </Card>
  )
}
