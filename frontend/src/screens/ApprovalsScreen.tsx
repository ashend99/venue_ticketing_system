import { useCallback, useEffect, useState } from 'react'

import { api, ApiError } from '../api'
import type { Approval } from '../types'
import { Notices, PageHeader } from '../ui'
import RefundQueue from './RefundQueue'

/** Requests waiting for a decision, the user's own requests, and refunds that are stuck. */
export default function ApprovalsScreen() {
  const [toDecide, setToDecide] = useState<Approval[]>([])
  const [mine, setMine] = useState<Approval[]>([])
  const [error, setError] = useState('')

  // Fetching is kept apart from setting state so the effect can apply results in a callback.
  const fetchAll = useCallback(
    async () =>
      [
        await api<Approval[]>('GET', '/admin/approvals?scope=to_decide'),
        await api<Approval[]>('GET', '/admin/approvals'),
      ] as const,
    [],
  )
  const apply = useCallback(([waiting, own]: readonly [Approval[], Approval[]]) => {
    setToDecide(waiting)
    setMine(own)
  }, [])
  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : 'Could not load approvals.')

  useEffect(() => {
    fetchAll().then(apply, fail)
  }, [fetchAll, apply])

  async function act(id: string, verb: 'approve' | 'reject' | 'cancel') {
    setError('')
    try {
      await api('POST', `/admin/approvals/${id}/${verb}`, {})
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
    await fetchAll().then(apply, fail)
  }

  return (
    <section>
      <PageHeader
        title="Approvals"
        subtitle="Requests that need a decision before they go ahead."
      />
      <Notices error={error} />

      <h2>Waiting for your decision</h2>
      {toDecide.length === 0 ? (
        <p>Nothing is waiting.</p>
      ) : (
        <ul className="rows">
          {toDecide.map((item) => (
            <li key={item.id}>
              <span className="row-main">
                <strong>{item.action_label}</strong> — {item.summary}{' '}
                <em>({item.requester_email})</em>
              </span>
              <div className="actions">
                <button type="button" onClick={() => act(item.id, 'approve')}>
                  Approve
                </button>
                <button type="button" className="danger" onClick={() => act(item.id, 'reject')}>
                  Reject
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      <h2>Your requests</h2>
      {mine.length === 0 ? (
        <p>You have not asked for anything.</p>
      ) : (
        <ul className="rows">
          {mine.map((item) => (
            <li key={item.id}>
              <span className="row-main">
                <strong>{item.action_label}</strong> — {item.summary} <span>[{item.status}]</span>
              </span>
              {item.status === 'pending' && (
                <button type="button" className="secondary" onClick={() => act(item.id, 'cancel')}>
                  Withdraw
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <RefundQueue />
    </section>
  )
}
