import { useState } from 'react'

import { api, ApiError } from './api'

/** Two steps the buyer confirms with an emailed code: ask for the code, then enter it. */
export default function CodeConfirm({
  heading,
  intro,
  sendPath,
  confirmPath,
  confirmLabel,
  onDone,
}: {
  heading: string
  intro: string
  sendPath: string
  confirmPath: string
  confirmLabel: string
  onDone: (message: string) => void
}) {
  const [sent, setSent] = useState(false)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')

  async function step(path: string, body: unknown, after: () => void) {
    setError('')
    try {
      await api('POST', path, body)
      after()
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'That did not work.')
    }
  }

  return (
    <section aria-label={heading}>
      <h2>{heading}</h2>
      <p>{intro}</p>
      {!sent ? (
        <button type="button" onClick={() => void step(sendPath, undefined, () => setSent(true))}>
          Email me a code
        </button>
      ) : (
        <>
          <label>
            Code from your email
            <input value={code} inputMode="numeric" onChange={(e) => setCode(e.target.value)} />
          </label>
          <button
            type="button"
            disabled={!code}
            onClick={() => void step(confirmPath, { code }, () => onDone(confirmLabel))}
          >
            {confirmLabel}
          </button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
