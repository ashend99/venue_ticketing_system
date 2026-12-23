import { type FormEvent, useCallback, useEffect, useState } from 'react'

import { api } from '../api'
import { ConfirmDialog, Notices, Panel } from '../ui'

interface Template {
  id: string
  name: string
  amount_minor: number
  amount_display: string
}

/** Amounts are typed in whole currency units and stored in minor units. */
const minor = (text: string) => Math.round(Number(text) * 100)

/**
 * Default prices: the list every new event starts with. Changing it never touches events that
 * already exist.
 */
export default function PriceTemplates() {
  const [templates, setTemplates] = useState<Template[]>([])
  const [name, setName] = useState('')
  const [amount, setAmount] = useState('')
  const [edit, setEdit] = useState<{ id: string; amount: string } | null>(null)
  const [toDelete, setToDelete] = useState<Template | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const load = useCallback(
    () =>
      api<Template[]>('GET', '/admin/price-templates').then(setTemplates, () =>
        setError('Could not load the default prices.'),
      ),
    [],
  )
  useEffect(() => {
    void load()
  }, [load])

  /** Runs a change, shows the result, then reloads the list. Returns true when it worked. */
  async function attempt(run: () => Promise<unknown>, done: string): Promise<boolean> {
    setError('')
    setMessage('')
    try {
      await run()
      setMessage(done)
      await load()
      return true
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Something went wrong.')
      return false
    }
  }

  function add(e: FormEvent) {
    e.preventDefault()
    void attempt(
      () => api('POST', '/admin/price-templates', { name, amount_minor: minor(amount) }),
      'Default price added.',
    ).then((ok) => {
      if (ok) {
        setName('')
        setAmount('')
      }
    })
  }

  return (
    <Panel
      title="Default prices"
      hint="Every new event starts with these prices. Events you already made are not changed."
    >
      <Notices message={message} error={error} />
      {templates.length === 0 ? (
        <p className="empty">No default prices yet. New events start with none.</p>
      ) : (
        <ul className="rows" aria-label="Default prices">
          {templates.map((t) => (
            <li key={t.id}>
              <div className="row-main">
                <strong>{t.name}</strong>
                {edit?.id !== t.id && <span className="amount">{t.amount_display}</span>}
              </div>
              {edit?.id === t.id ? (
                <div className="actions">
                  <input
                    aria-label={`New amount for ${t.name}`}
                    type="number"
                    step="0.01"
                    min="0"
                    value={edit.amount}
                    onChange={(e) => setEdit({ ...edit, amount: e.target.value })}
                  />
                  <button
                    type="button"
                    disabled={edit.amount === ''}
                    onClick={() =>
                      void attempt(
                        () =>
                          api('PATCH', `/admin/tiers/${t.id}`, {
                            amount_minor: minor(edit.amount),
                          }),
                        'Default price changed.',
                      ).then((ok) => ok && setEdit(null))
                    }
                  >
                    Save price
                  </button>
                  <button type="button" className="secondary" onClick={() => setEdit(null)}>
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="actions">
                  <button
                    type="button"
                    className="secondary"
                    aria-label={`Change default price of ${t.name}`}
                    onClick={() => setEdit({ id: t.id, amount: String(t.amount_minor / 100) })}
                  >
                    Change
                  </button>
                  <button
                    type="button"
                    className="danger"
                    aria-label={`Delete default price ${t.name}`}
                    onClick={() => setToDelete(t)}
                  >
                    Delete
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={add} className="inline-form">
        <h3>Add a default price</h3>
        <label>
          Price name
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </label>
        <label>
          Amount
          <input
            type="number"
            step="0.01"
            min="0"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            required
          />
        </label>
        <div className="form-actions">
          <button type="submit">Add default price</button>
        </div>
      </form>
      {toDelete && (
        <ConfirmDialog
          title={`Delete ${toDelete.name}?`}
          onCancel={() => setToDelete(null)}
          onConfirm={() => {
            const target = toDelete
            setToDelete(null)
            void attempt(() => api('DELETE', `/admin/tiers/${target.id}`), 'Default price deleted.')
          }}
        >
          <p>New events will no longer start with this price. Existing events keep theirs.</p>
        </ConfirmDialog>
      )}
    </Panel>
  )
}
