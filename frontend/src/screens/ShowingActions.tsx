import { useEffect, useState } from 'react'

import { Notices } from '../ui'
import { api, ApiError } from '../api'
import { approvalFor } from '../approvals'
import { useAuth } from '../AuthContext'
import type { OccurrenceInfo, PostponementDetail, ShowingProgress } from '../types'

type Option = 'keep' | 'keep_refund' | 'start_over'

const OPTION_LABEL: Record<Option, string> = {
  keep: 'Keep tickets and seats',
  keep_refund: 'Keep tickets, offer refunds',
  start_over: 'Start over (refund everyone)',
}

const iso = (local: string) => (local ? new Date(local).toISOString() : null)

/** Cancel, postpone, set a new date, refund and the call list for one date of an event. */
export default function ShowingActions({
  occurrence,
  onChanged,
}: {
  occurrence: OccurrenceInfo
  onChanged: () => void
}) {
  const { modeFor } = useAuth()
  const [open, setOpen] = useState<'cancel' | 'postpone' | ''>('')
  const [message, setMessage] = useState('')
  const [reason, setReason] = useState('')
  const [plan, setPlan] = useState({
    option: 'keep' as Option,
    known: false,
    starts: '',
    ends: '',
    until: '',
    percent: '100',
    note: '',
  })
  const [newDate, setNewDate] = useState({ starts: '', ends: '' })
  const [detail, setDetail] = useState<PostponementDetail | null>(null)
  const [progress, setProgress] = useState<ShowingProgress | null>(null)
  const status = occurrence.status

  useEffect(() => {
    if (status === 'postponed') {
      api<PostponementDetail>('GET', `/admin/occurrences/${occurrence.id}/postponement`).then(
        setDetail,
        () => setDetail(null),
      )
    }
    if (status === 'cancelled') {
      api<ShowingProgress>('GET', `/admin/occurrences/${occurrence.id}/progress`).then(
        setProgress,
        () => setProgress(null),
      )
    }
  }, [occurrence.id, status])

  /** Runs an action: asks for approval first when the role needs it. */
  async function run(
    action: string,
    send: (approvalId?: string) => Promise<string>,
    summary: string,
  ) {
    setMessage('')
    try {
      const approval = await approvalFor(modeFor(action), action, summary)
      if (approval.stop) return setMessage(approval.stop)
      setMessage(await send(approval.id))
      onChanged()
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
  }

  const base = `/admin/occurrences/${occurrence.id}`
  const mayCancel = modeFor('occurrence.cancel') !== 'not_allowed'
  const mayPostpone = modeFor('occurrence.postpone') !== 'not_allowed'
  const live = status === 'published' || status === 'paused' || status === 'postponed'

  return (
    <div>
      <div className="form-actions">
        {live && mayCancel && (
          <button type="button" onClick={() => setOpen(open === 'cancel' ? '' : 'cancel')}>
            Cancel this date
          </button>
        )}
        {live && mayPostpone && (
          <button type="button" onClick={() => setOpen(open === 'postpone' ? '' : 'postpone')}>
            Postpone
          </button>
        )}
      </div>

      {open === 'cancel' && (
        <div role="group" aria-label="Cancel this date">
          <p>
            Sales stop now and every order for this date is cancelled. Giving money back is a
            separate step.
          </p>
          <label>
            Reason
            <input value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button
            type="button"
            onClick={() =>
              void run(
                'occurrence.cancel',
                async (id) => {
                  const done = await api<ShowingProgress>('POST', `${base}/cancel`, {
                    reason,
                    approval_id: id,
                  })
                  setOpen('')
                  setProgress(done)
                  return 'Date cancelled. Its orders are being cancelled.'
                },
                'cancel a date',
              )
            }
          >
            Confirm: cancel this date
          </button>
        </div>
      )}

      {open === 'postpone' && (
        <div role="group" aria-label="Postpone this date">
          <label>
            What happens to the tickets
            <select
              value={plan.option}
              onChange={(e) => setPlan({ ...plan, option: e.target.value as Option })}
            >
              {(Object.keys(OPTION_LABEL) as Option[]).map((key) => (
                <option key={key} value={key}>
                  {OPTION_LABEL[key]}
                </option>
              ))}
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={plan.known}
              onChange={(e) => setPlan({ ...plan, known: e.target.checked })}
            />
            The new date is already known
          </label>
          {plan.known && (
            <>
              <label>
                New start
                <input
                  type="datetime-local"
                  value={plan.starts}
                  onChange={(e) => setPlan({ ...plan, starts: e.target.value })}
                />
              </label>
              <label>
                New end
                <input
                  type="datetime-local"
                  value={plan.ends}
                  onChange={(e) => setPlan({ ...plan, ends: e.target.value })}
                />
              </label>
            </>
          )}
          {plan.option === 'keep_refund' && (
            <>
              <label>
                Refunds can be asked for until
                <input
                  type="datetime-local"
                  value={plan.until}
                  onChange={(e) => setPlan({ ...plan, until: e.target.value })}
                />
              </label>
              <label>
                Share refunded (%)
                <input
                  type="number"
                  min="1"
                  max="100"
                  value={plan.percent}
                  onChange={(e) => setPlan({ ...plan, percent: e.target.value })}
                />
              </label>
            </>
          )}
          <label>
            Message to buyers (optional)
            <textarea
              value={plan.note}
              onChange={(e) => setPlan({ ...plan, note: e.target.value })}
            />
          </label>
          <button
            type="button"
            onClick={() =>
              void run(
                'occurrence.postpone',
                async (id) => {
                  await api('POST', `${base}/postpone`, {
                    option: plan.option,
                    new_starts_at: plan.known ? iso(plan.starts) : null,
                    new_ends_at: plan.known ? iso(plan.ends) : null,
                    refund_until: plan.option === 'keep_refund' ? iso(plan.until) : null,
                    refund_percent: Number(plan.percent) || 100,
                    message: plan.note,
                    approval_id: id,
                  })
                  setOpen('')
                  return 'Postponed. Buyers are being emailed.'
                },
                'postpone a date',
              )
            }
          >
            Announce postponement
          </button>
        </div>
      )}

      {status === 'postponed' && (
        <div role="group" aria-label="New date">
          <p>
            This date is postponed
            {detail?.plan && !detail.plan.new_starts_at ? ' and has no new date yet' : ''}.
            {detail?.emails_sent !== undefined &&
              ` Emails sent: ${detail.emails_sent}, waiting: ${detail.emails_waiting}.`}
          </p>
          <label>
            Set the new start
            <input
              type="datetime-local"
              value={newDate.starts}
              onChange={(e) => setNewDate({ ...newDate, starts: e.target.value })}
            />
          </label>
          <label>
            Set the new end
            <input
              type="datetime-local"
              value={newDate.ends}
              onChange={(e) => setNewDate({ ...newDate, ends: e.target.value })}
            />
          </label>
          <button
            type="button"
            disabled={!newDate.starts || !newDate.ends}
            onClick={() =>
              void run(
                'occurrence.postpone',
                async (id) => {
                  await api('POST', `${base}/new-date`, {
                    new_starts_at: iso(newDate.starts),
                    new_ends_at: iso(newDate.ends),
                    approval_id: id,
                  })
                  return 'New date set. Sales resume and buyers are being emailed.'
                },
                'set a new date',
              )
            }
          >
            Set new date
          </button>
          {detail && detail.call_list.length > 0 && (
            <>
              <h4>Call these buyers</h4>
              <ul>
                {detail.call_list.map((row) => (
                  <li key={row.order_id}>
                    {row.reference}: {row.email}
                    {row.name && ` (${row.name})`}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}

      {status === 'cancelled' && (
        <div role="group" aria-label="After cancelling">
          {progress && (
            <p>
              Orders cancelled: {progress.total - progress.remaining} of {progress.total}.
            </p>
          )}
          {modeFor('refund.create') !== 'not_allowed' && (
            <button
              type="button"
              onClick={() =>
                void run(
                  'refund.create',
                  async (id) => {
                    const done = await api<{ refunds: number }>('POST', `${base}/refunds`, {
                      approval_id: id,
                    })
                    return `${done.refunds} refund(s) started.`
                  },
                  'refund a cancelled date',
                )
              }
            >
              Refund everyone
            </button>
          )}
        </div>
      )}
      <Notices message={message} />
    </div>
  )
}
