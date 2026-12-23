import { useState } from 'react'
import type { FormEvent } from 'react'

import { api, ApiError } from '../api'
import { useAuth } from '../AuthContext'
import type { User } from '../types'

type Step = 'password' | 'code' | 'enrol' | 'recovery'

interface LoginResult {
  status: 'ok' | 'second_step_required' | 'enrolment_required'
  user?: User
}

/** Sign in with a password, then the second step when the account needs one. */
export default function SignInScreen() {
  const { setUser, sessionEnded } = useAuth()
  const [step, setStep] = useState<Step>('password')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [secret, setSecret] = useState('')
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([])
  const [pendingUser, setPendingUser] = useState<User | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Something went wrong.')
    } finally {
      setBusy(false)
    }
  }

  function submitPassword(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      const result = await api<LoginResult>('POST', '/auth/login', { email, password })
      setPassword('')
      if (result.status === 'ok' && result.user) setUser(result.user)
      else if (result.status === 'second_step_required') setStep('code')
      else {
        const setup = await api<{ secret: string }>('POST', '/auth/totp/setup')
        setSecret(setup.secret)
        setStep('enrol')
      }
    })
  }

  function submitCode(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      if (step === 'code') {
        const result = await api<LoginResult>('POST', '/auth/second-step', { code })
        if (result.user) setUser(result.user)
      } else {
        const result = await api<{ recovery_codes: string[]; user?: User }>(
          'POST',
          '/auth/totp/confirm',
          { code },
        )
        setRecoveryCodes(result.recovery_codes)
        // Hold the user back until they have seen their recovery codes.
        setPendingUser(result.user ?? null)
        setStep('recovery')
      }
      setCode('')
    })
  }

  if (step === 'recovery') {
    return (
      <main className="card">
        <h1>Save your recovery codes</h1>
        <p>Each code works once if you lose your phone. They will not be shown again.</p>
        <ul aria-label="Recovery codes">
          {recoveryCodes.map((item) => (
            <li key={item}>
              <code>{item}</code>
            </li>
          ))}
        </ul>
        <button type="button" onClick={() => pendingUser && setUser(pendingUser)}>
          I have saved them
        </button>
      </main>
    )
  }

  return (
    <main className="card">
      <h1>Sign in</h1>
      {sessionEnded && (
        <p role="status">
          Your session ended, so please sign in again. Anything you had not saved was not kept.
        </p>
      )}
      {step === 'password' ? (
        <form onSubmit={submitPassword}>
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              autoComplete="username"
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            Continue
          </button>
        </form>
      ) : (
        <form onSubmit={submitCode}>
          {step === 'enrol' && (
            <p>
              Add this key to an authenticator app, then enter the 6-digit code it shows.
              <br />
              <code aria-label="Setup key">{secret}</code>
            </p>
          )}
          <label>
            {step === 'enrol'
              ? '6-digit code'
              : 'Code from your authenticator app, or a recovery code'}
            <input
              value={code}
              onChange={(event) => setCode(event.target.value)}
              autoComplete="one-time-code"
              required
            />
          </label>
          <button type="submit" disabled={busy}>
            {step === 'enrol' ? 'Confirm' : 'Sign in'}
          </button>
        </form>
      )}
      {error && <p role="alert">{error}</p>}
    </main>
  )
}
