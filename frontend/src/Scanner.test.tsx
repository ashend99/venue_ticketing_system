import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'
import type { Mode } from './types'

const SHOWING = {
  id: 'oc1',
  event: 'Concert',
  room: 'Hall',
  location: 'Main',
  starts_at: '2030-02-01T18:00:00Z',
  ends_at: '2030-02-01T20:00:00Z',
}

beforeEach(() => {
  window.history.pushState({}, '', '/scan')
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
  window.history.pushState({}, '', '/')
  localStorage.clear()
})

describe('scanner page', () => {
  it('pairs with a code and keeps the device token', async () => {
    mockApi({
      'POST /scanner/pair': () => ({ status: 201, json: { name: 'Door', token: 'tok1' } }),
      'GET /scan/occurrences': () => ({ json: [SHOWING] }),
    })
    render(<App />)
    fireEvent.change(screen.getByLabelText('Pairing code'), { target: { value: 'ABCD-2345' } })
    fireEvent.click(screen.getByRole('button', { name: 'Pair' }))
    expect(await screen.findByLabelText('Checking')).toBeInTheDocument()
    expect(localStorage.getItem('scanner_token')).toBe('tok1')
  })

  it('shows why a code could not pair', async () => {
    mockApi({
      'POST /scanner/pair': () => ({ status: 400, json: { detail: 'That code is not valid.' } }),
    })
    render(<App />)
    fireEvent.change(screen.getByLabelText('Pairing code'), { target: { value: 'WRONG' } })
    fireEvent.click(screen.getByRole('button', { name: 'Pair' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('not valid')
    expect(localStorage.getItem('scanner_token')).toBeNull()
  })

  async function paired(redeem: () => { status?: number; json?: unknown }) {
    localStorage.setItem('scanner_token', 'tok1')
    const calls = mockApi({
      'GET /scan/occurrences': () => ({ json: [SHOWING] }),
      'POST /scan/redeem': redeem,
    })
    render(<App />)
    await screen.findByRole('option', { name: /Concert/ })
    return calls
  }

  async function check(code: string) {
    fireEvent.change(screen.getByLabelText('Type a code'), { target: { value: code } })
    fireEvent.click(screen.getByRole('button', { name: 'Check' }))
  }

  it('lets a good ticket in, for the preselected showing', async () => {
    const calls = await paired(() => ({ json: { result: 'accepted', seat_key: 'A1' } }))
    await check('T1.code')
    expect(await screen.findByText('Let in: seat A1')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /scan/redeem')?.body).toEqual({
      occurrence: 'oc1',
      token: 'T1.code',
    })
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.queryByRole('status', { name: 'Accepted' })).toBeNull()
  })

  it('says why a ticket is refused, with the first use time', async () => {
    await paired(() => ({
      json: {
        result: 'refused',
        reason: 'already_used',
        message: 'This ticket was already used.',
        seat_key: 'A1',
        used_at: '2030-02-01T17:30:00Z',
        used_where: 'Main door',
      },
    }))
    await check('T1.code')
    const refused = await screen.findByRole('status', { name: 'Refused' })
    expect(refused).toHaveTextContent('already used')
    expect(refused).toHaveTextContent('Main door')
  })

  it('shows the right showing for a ticket from another showing', async () => {
    await paired(() => ({
      json: {
        result: 'refused',
        reason: 'wrong_showing',
        message: 'This ticket is for a different showing.',
        event: 'Other Show',
        starts_at: '2030-03-01T18:00:00Z',
      },
    }))
    await check('T1.code')
    expect(await screen.findByText(/It is for Other Show/)).toBeInTheDocument()
  })

  it('shows when entry opens', async () => {
    await paired(() => ({
      json: {
        result: 'refused',
        reason: 'entry_not_open',
        message: 'Entry is not open yet.',
        opens_at: '2030-02-01T16:00:00Z',
      },
    }))
    await check('T1.code')
    expect(await screen.findByText(/Opens/)).toBeInTheDocument()
  })

  it('goes back to pairing when the device was revoked', async () => {
    await paired(() => ({ status: 401, json: { detail: 'revoked' } }))
    await check('T1.code')
    expect(await screen.findByRole('alert')).toHaveTextContent('no longer paired')
    expect(localStorage.getItem('scanner_token')).toBeNull()
    expect(screen.getByLabelText('Pairing code')).toBeInTheDocument()
  })

  it('asks to try again when the server cannot be reached', async () => {
    await paired(() => ({ status: 500, json: { detail: 'broken' } }))
    await check('T1.code')
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again')
  })

  it('goes back to pairing when the showings list is refused', async () => {
    localStorage.setItem('scanner_token', 'gone')
    mockApi({ 'GET /scan/occurrences': () => ({ status: 401, json: {} }) })
    render(<App />)
    expect(await screen.findByLabelText('Pairing code')).toBeInTheDocument()
  })

  it('says when there are no showings today', async () => {
    localStorage.setItem('scanner_token', 'tok1')
    mockApi({ 'GET /scan/occurrences': () => ({ json: [] }) })
    render(<App />)
    expect(await screen.findByText('No showings today.')).toBeInTheDocument()
  })
})

describe('scanners screen', () => {
  beforeEach(() => window.history.pushState({}, '', '/'))

  const DEVICE = {
    id: 'd1',
    name: 'Main door',
    paired_at: '2030-01-01T10:00:00Z',
    last_seen_at: null,
    revoked_at: null,
  }
  const TICKET = {
    id: 't1',
    seat_key: 'A1',
    status: 'valid',
    event: 'Concert',
    starts_at: '2030-02-01T18:00:00Z',
    order_reference: 'ABCD2345',
    used_at: null,
  }

  function signedIn(modes: Record<string, Mode>) {
    const user = makeUser('manager', modes)
    return {
      'GET /auth/me': () => ({ json: user }),
      'GET /display-settings': () => ({ json: { tenant_name: 'R', time_zone: 'UTC' } }),
      'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    }
  }

  it('makes a pairing code and revokes a device', async () => {
    let revoked = false
    const calls = mockApi({
      ...signedIn({ 'scanner.manage': 'allowed' }),
      'GET /admin/scanners': () => ({
        json: [{ ...DEVICE, revoked_at: revoked ? '2030-01-02T00:00:00Z' : null }],
      }),
      'POST /admin/scanners': () => ({
        status: 201,
        json: { code: 'ABCD-2345', expires_at: '2030-01-01T10:10:00Z' },
      }),
      'POST /admin/scanners/d1/revoke': () => {
        revoked = true
        return { json: DEVICE }
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Scanners' }))
    fireEvent.change(await screen.findByLabelText('Name of the scanner'), {
      target: { value: 'Side door' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Make a code' }))
    expect(await screen.findByText('ABCD-2345')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/scanners')?.body).toEqual({ name: 'Side door' })
    expect(screen.queryByText('Admit by hand')).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke Main door' }))
    expect(await screen.findByText('Revoked')).toBeInTheDocument()
  })

  it('admits by hand with a reason, and shows an error when refused', async () => {
    let used = false
    const calls = mockApi({
      ...signedIn({ 'ticket.admit_manual': 'allowed' }),
      'GET /admin/tickets?q=ABCD2345': () => ({
        json: [
          {
            ...TICKET,
            status: used ? 'used' : 'valid',
            used_at: used ? '2030-02-01T17:00:00Z' : null,
          },
        ],
      }),
      'POST /admin/tickets/t1/admit': (body) => {
        if (!(body as { reason: string }).reason)
          return { status: 400, json: { detail: 'Say why you are admitting by hand.' } }
        used = true
        return { json: { seat_key: 'A1' } }
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Scanners' }))
    expect(screen.queryByText('Pair a scanner')).toBeNull()
    fireEvent.change(await screen.findByLabelText(/Find a ticket/), {
      target: { value: 'ABCD2345' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Find' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Admit seat A1' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Say why')
    fireEvent.change(screen.getByLabelText('Reason for A1'), { target: { value: 'Phone died' } })
    fireEvent.click(screen.getByRole('button', { name: 'Admit seat A1' }))
    expect(await screen.findByText('Seat A1 admitted.')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText(/used/)).toBeInTheDocument())
    expect(calls.some((c) => c.key === 'POST /admin/tickets/t1/admit')).toBe(true)
  })
})
