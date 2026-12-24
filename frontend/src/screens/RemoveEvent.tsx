import { useEffect, useState } from 'react'

import { api } from '../api'
import { useAuth } from '../AuthContext'
import type { Approval, EventInfo } from '../types'
import { ConfirmDialog } from '../ui'

type Choice = 'refund' | 'cancel' | 'keep'

const CHOICES: { value: Choice; label: string; text: string }[] = [
  {
    value: 'refund',
    label: 'Cancel and refund everyone',
    text: 'Tickets stop working, buyers are emailed and refunded in full.',
  },
  {
    value: 'cancel',
    label: 'Cancel, refund later',
    text: 'Tickets stop working and buyers are emailed. You start refunds yourself.',
  },
  {
    value: 'keep',
    label: 'Keep the tickets',
    text: 'The showings still happen. Selling stops and the event leaves the site.',
  },
]

/** Asks what happens to sold tickets, then removes a published event. */
export default function RemoveEvent({
  event,
  attempt,
  onClose,
}: {
  event: EventInfo
  attempt: (run: () => Promise<unknown>, done: string) => Promise<boolean>
  onClose: () => void
}) {
  const { modeFor } = useAuth()
  const needsApproval = modeFor('event.delete') === 'needs_approval'
  const [summary, setSummary] = useState<{ showings: number; tickets: number } | null>(null)
  const [choice, setChoice] = useState<Choice | ''>('')
  const [typed, setTyped] = useState('')

  useEffect(() => {
    api<{ showings: number; tickets: number }>('GET', `/admin/events/${event.id}/removal`).then(
      setSummary,
      () => setSummary(null),
    )
  }, [event.id])

  /** Removes now, or asks the owner first when this role has to. */
  async function remove() {
    const chosen = choice as Choice
    let approvalId: string | undefined
    if (needsApproval) {
      const approved = await api<(Approval & { payload?: Record<string, string> })[]>(
        'GET',
        '/admin/approvals?status=approved',
      )
      // An approval counts only for this event and this choice.
      approvalId = approved.find(
        (a) =>
          a.action === 'event.delete' &&
          a.payload?.event_id === event.id &&
          a.payload?.tickets === chosen,
      )?.id
      if (!approvalId) {
        const label = CHOICES.find((c) => c.value === chosen)?.label
        await api('POST', '/admin/approvals', {
          action: 'event.delete',
          summary: `Delete a published event: ${event.name} (${label})`,
          payload: { event_id: event.id, tickets: chosen },
        })
        return 'asked'
      }
    }
    await api('POST', `/admin/events/${event.id}/removal`, {
      tickets: chosen,
      approval_id: approvalId,
    })
    return 'removed'
  }

  function confirm() {
    onClose()
    let asked = false
    void attempt(async () => {
      asked = (await remove()) === 'asked'
      if (asked) {
        throw new Error(
          "This needs the owner's approval. We asked for it. Delete again once it is approved.",
        )
      }
    }, `Deleted ${event.name}.`)
  }

  return (
    <ConfirmDialog
      title={`Delete ${event.name}?`}
      confirmLabel="Delete event"
      confirmDisabled={!choice || typed.trim() !== event.name}
      onCancel={onClose}
      onConfirm={confirm}
    >
      {summary && (
        <p>
          {summary.tickets} {summary.tickets === 1 ? 'ticket is' : 'tickets are'} sold for{' '}
          {summary.showings} upcoming {summary.showings === 1 ? 'showing' : 'showings'}. What should
          happen to them?
        </p>
      )}
      <fieldset className="option-set stacked">
        <legend>Sold tickets</legend>
        {CHOICES.map((item) => (
          <label key={item.value}>
            <input
              type="radio"
              name="tickets"
              checked={choice === item.value}
              onChange={() => setChoice(item.value)}
            />
            {item.label}
            <small>{item.text}</small>
          </label>
        ))}
      </fieldset>
      <p>Draft dates are removed. Orders, payments and reports are kept.</p>
      <label>
        Type the event name to confirm
        <input value={typed} onChange={(e) => setTyped(e.target.value)} />
      </label>
    </ConfirmDialog>
  )
}
