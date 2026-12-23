import { useCallback, useEffect, useState } from 'react'

import { Notices } from '../ui'
import { api, ApiError } from '../api'
import type { RefundRow } from '../types'

/** Refunds the payment provider keeps refusing: try again, or mark one paid another way. */
export default function RefundQueue() {
  const [rows, setRows] = useState<RefundRow[]>([])
  // Roles that may never refund are refused by the server, so the section stays hidden.
  const [visible, setVisible] = useState(false)
  const [references, setReferences] = useState<Record<string, string>>({})
  const [message, setMessage] = useState('')

  const load = useCallback(
    () =>
      api<RefundRow[]>('GET', '/admin/refunds').then(
        (found) => {
          setRows(found)
          setVisible(true)
        },
        () => setVisible(false),
      ),
    [],
  )
  useEffect(() => {
    void load()
  }, [load])

  async function act(id: string, verb: 'retry' | 'mark-done') {
    setMessage('')
    try {
      await api('POST', `/admin/refunds/${id}/${verb}`, { reference: references[id] ?? '' })
      setMessage(verb === 'retry' ? 'Tried again.' : 'Marked as paid by hand.')
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
    await load()
  }

  if (!visible) return null

  return (
    <>
      <h2>Refunds that need attention</h2>
      <Notices message={message} />
      {rows.length === 0 ? (
        <p>No refunds are stuck.</p>
      ) : (
        <ul className="rows">
          {rows.map((row) => (
            <li key={row.id}>
              <span className="row-main">
                Order {row.reference}: {row.amount_display} ({row.status.replace('_', ' ')})
                {row.last_error && <small> — {row.last_error}</small>}
              </span>
              <div className="actions">
                <button type="button" onClick={() => void act(row.id, 'retry')}>
                  Try again
                </button>
              </div>
              <div className="toolbar-row">
                <label>
                  How it was paid ({row.reference})
                  <input
                    value={references[row.id] ?? ''}
                    onChange={(e) => setReferences({ ...references, [row.id]: e.target.value })}
                  />
                </label>
                <button
                  type="button"
                  disabled={!references[row.id]}
                  onClick={() => void act(row.id, 'mark-done')}
                >
                  Mark done by hand
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
