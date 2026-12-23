import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const signedOut = { 'GET /auth/me': () => ({ status: 403, json: { detail: 'no' } }) }

function type(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

describe('sign in', () => {
  it('shows the sign-in form when nobody is signed in', async () => {
    mockApi(signedOut)
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })

  it('signs a user in with just a password when no second step is needed', async () => {
    const calls = mockApi({
      ...signedOut,
      'POST /auth/login': () => ({ json: { status: 'ok', user: makeUser('box_office') } }),
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Sign in' })
    type('Email', 'ana@example.com')
    type('Password', 'a-long-password')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    expect(await screen.findByRole('navigation', { name: 'Main menu' })).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /auth/login')?.body).toEqual({
      email: 'ana@example.com',
      password: 'a-long-password',
    })
  })

  it('shows a clear message when the sign-in is refused', async () => {
    mockApi({
      ...signedOut,
      'POST /auth/login': () => ({ status: 401, json: { detail: 'Wrong email or password.' } }),
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Sign in' })
    type('Email', 'ana@example.com')
    type('Password', 'nope')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong email or password.')
  })

  it('shows the server reason, including how long a locked account stays locked', async () => {
    mockApi({
      ...signedOut,
      'POST /auth/login': () => ({
        status: 401,
        json: {
          code: 'locked',
          detail: 'Too many wrong attempts. This account is locked for 12 minutes.',
        },
      }),
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Sign in' })
    type('Email', 'ana@example.com')
    type('Password', 'nope')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('locked for 12 minutes')
  })

  it('goes back to sign-in with a note when the session ends while working', async () => {
    let signedIn = true
    mockApi({
      'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
      'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
      'GET /auth/me': () =>
        signedIn
          ? { json: makeUser('owner', { 'settings.manage': 'allowed' }) }
          : { status: 403, json: {} },
      'GET /admin/setup': () => {
        signedIn = false
        return {
          status: 403,
          json: { detail: 'Authentication credentials were not provided.' },
        }
      },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Setup' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Your session ended')
  })

  it('asks for the code when the account needs the second step', async () => {
    mockApi({
      ...signedOut,
      'POST /auth/login': () => ({ json: { status: 'second_step_required' } }),
      'POST /auth/second-step': (body) => {
        expect(body).toEqual({ code: '123456' })
        return { json: { status: 'ok', user: makeUser('owner') } }
      },
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Sign in' })
    type('Email', 'boss@example.com')
    type('Password', 'a-long-password')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.change(await screen.findByLabelText(/Code from your authenticator/), {
      target: { value: '123456' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('navigation', { name: 'Main menu' })).toBeInTheDocument()
  })

  it('walks a new user through setting up the app and saving recovery codes', async () => {
    mockApi({
      ...signedOut,
      'POST /auth/login': () => ({ json: { status: 'enrolment_required' } }),
      'POST /auth/totp/setup': () => ({ json: { secret: 'ABCDEF', otpauth_uri: 'otpauth://x' } }),
      'POST /auth/totp/confirm': () => ({
        json: { recovery_codes: ['code-one', 'code-two'], user: makeUser('owner') },
      }),
    })
    render(<App />)
    await screen.findByRole('heading', { name: 'Sign in' })
    type('Email', 'boss@example.com')
    type('Password', 'a-long-password')
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))

    expect(await screen.findByLabelText('Setup key')).toHaveTextContent('ABCDEF')
    type('6-digit code', '654321')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))

    const list = await screen.findByRole('list', { name: 'Recovery codes' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    // Not signed in until the codes are acknowledged.
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'I have saved them' }))
    expect(await screen.findByRole('navigation', { name: 'Main menu' })).toBeInTheDocument()
  })
})

describe('menu by role', () => {
  const approvals = {
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/approvals': () => ({ json: [] }),
  }

  it('hides staff and permissions from someone who may not manage them', async () => {
    mockApi({ 'GET /auth/me': () => ({ json: makeUser('box_office') }), ...approvals })
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Approvals' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Staff and permissions' })).not.toBeInTheDocument()
  })

  it('shows staff and permissions to someone who may', async () => {
    mockApi({
      'GET /auth/me': () => ({
        json: makeUser('owner', { 'staff.manage': 'allowed', 'role.manage': 'allowed' }),
      }),
      ...approvals,
    })
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Staff and permissions' })).toBeInTheDocument()
  })

  it('signs out', async () => {
    mockApi({
      'GET /auth/me': () => ({ json: makeUser('box_office') }),
      'POST /auth/logout': () => ({ status: 204 }),
      ...approvals,
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument()
  })
})

describe('approvals screen', () => {
  it('lets a manager approve a waiting request and refreshes the list', async () => {
    let waiting = [
      {
        id: 'a1',
        action: 'order.cancel',
        action_label: 'Cancel tickets',
        summary: 'Cancel order 12',
        status: 'pending',
        requester_email: 'ana@example.com',
      },
    ]
    const calls = mockApi({
      'GET /auth/me': () => ({ json: makeUser('owner') }),
      'GET /admin/approvals?scope=to_decide': () => ({ json: waiting }),
      'GET /admin/approvals': () => ({ json: [] }),
      'POST /admin/approvals/a1/approve': () => {
        waiting = []
        return { json: {} }
      },
    })
    render(<App />)
    expect(await screen.findByText(/Cancel order 12/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByText('Nothing is waiting.')).toBeInTheDocument()
    expect(calls.some((c) => c.key === 'POST /admin/approvals/a1/approve')).toBe(true)
  })

  it('shows the server message when a decision is refused, and lets people withdraw', async () => {
    mockApi({
      'GET /auth/me': () => ({ json: makeUser('box_office') }),
      'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
      'GET /admin/approvals': () => ({
        json: [
          {
            id: 'a2',
            action_label: 'Cancel tickets',
            summary: 'Cancel order 7',
            status: 'pending',
            requester_email: 'me@example.com',
          },
        ],
      }),
      'POST /admin/approvals/a2/cancel': () => ({
        status: 400,
        json: { detail: 'Already decided.' },
      }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Withdraw' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Already decided.')
  })
})

describe('staff and permissions screen', () => {
  const role = (key: string, name: string, mode: string, edited = false) => ({
    id: `r-${key}`,
    key,
    name,
    built_in: true,
    requires_second_step: false,
    user_count: 1,
    permissions: { 'order.cancel': { mode, default: 'needs_approval', edited } },
  })
  const owner = makeUser('owner', { 'staff.manage': 'allowed', 'role.manage': 'allowed' })

  function routes(extra: Parameters<typeof mockApi>[0] = {}) {
    return {
      'GET /auth/me': () => ({ json: owner }),
      'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
      'GET /admin/approvals': () => ({ json: [] }),
      'GET /admin/roles': () => ({
        json: {
          actions: [
            {
              key: 'order.cancel',
              label: 'Cancel tickets',
              group: 'Orders',
              valid_modes: ['allowed', 'needs_approval', 'not_allowed'],
            },
          ],
          roles: [
            role('box_office', 'Box office', 'needs_approval'),
            role('owner', 'Owner', 'allowed', true),
          ],
        },
      }),
      'GET /admin/staff': () => ({
        json: {
          staff: [
            {
              id: 's1',
              email: 'ana@example.com',
              name: 'Ana',
              role: 'box_office',
              role_name: 'Box office',
              is_active: true,
              has_authenticator: false,
            },
          ],
          invitations: [
            { id: 'i1', email: 'wait@example.com', name: '', role: 'manager', expires_at: '' },
          ],
        },
      }),
      ...extra,
    }
  }

  async function open() {
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Staff and permissions' }))
  }

  it('lists staff, waiting invitations and every role in the permission table', async () => {
    mockApi(routes())
    await open()
    expect(await screen.findByText('ana@example.com')).toBeInTheDocument()
    expect(screen.getByText(/wait@example.com/)).toBeInTheDocument()
    expect(screen.getByLabelText('Cancel tickets for Box office')).toHaveValue('needs_approval')
    expect(screen.getByLabelText('Cancel tickets for Owner')).toHaveValue('allowed')
    expect(screen.getByTitle('Changed from the starting setting')).toBeInTheDocument()
  })

  it('saves a permission change', async () => {
    const calls = mockApi(routes({ 'PATCH /admin/roles/r-box_office': () => ({ json: {} }) }))
    await open()
    fireEvent.change(await screen.findByLabelText('Cancel tickets for Box office'), {
      target: { value: 'allowed' },
    })
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/roles/r-box_office')?.body).toEqual({
        permissions: { 'order.cancel': 'allowed' },
      }),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('Updated Box office.')
  })

  it('sends an invitation', async () => {
    const calls = mockApi(
      routes({ 'POST /admin/staff/invitations': () => ({ status: 201, json: {} }) }),
    )
    await open()
    fireEvent.change(await screen.findByLabelText('Email'), {
      target: { value: 'new@example.com' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }))
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Invitation sent to new@example.com.',
    )
    expect(calls.find((c) => c.key === 'POST /admin/staff/invitations')?.body).toEqual({
      email: 'new@example.com',
      role: 'r-box_office',
    })
  })

  it('switches a person off and shows refusals from the server', async () => {
    mockApi(
      routes({
        'PATCH /admin/staff/s1': () => ({
          status: 400,
          json: { detail: 'There must always be at least one active owner.' },
        }),
      }),
    )
    await open()
    fireEvent.click(await screen.findByRole('button', { name: 'Switch off' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('at least one active owner')
  })
})
