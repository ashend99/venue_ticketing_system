import { useState } from 'react'

import { api } from './api'

/** Development only: stands in for the provider's hosted payment page. */
export default function FakePayPage({ sessionId }: { sessionId: string }) {
  const [message, setMessage] = useState('')

  const send = async (outcome: 'pay' | 'fail') => {
    try {
      const result = await api<{ order: string }>('POST', `/payments/fake/${sessionId}/pay`, {
        outcome,
      })
      window.location.assign(`/site/orders/${result.order}`)
    } catch {
      setMessage('The test payment page is only available in development.')
    }
  }

  return (
    <div className="site-page narrow">
      <h1>Test payment</h1>
      <p>This page stands in for the payment provider while developing.</p>
      <button onClick={() => send('pay')}>Pay</button>{' '}
      <button onClick={() => send('fail')}>Fail</button>
      {message && <p role="alert">{message}</p>}
    </div>
  )
}
