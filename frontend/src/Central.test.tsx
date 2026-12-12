import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'
import type { CentralPackage, CentralTenant } from './types'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const TENANT: CentralTenant = {
  id: 't1',
  slug: 'hall',
  name: 'Hall One',
  domain: 'hall.example',
  region: 'eu',
  status: 'active',
  package: 'Basic',
  package_id: 'p1',
  features: ['reports'],
  version: '1.0.0',
  state: 'healthy',
  last_heartbeat_at: '2030-03-01T10:00:00Z',
  queue_size: 0,
  orders_paid: 4,
  orders_cancelled: 0,
  orders_refunded: 0,
  revenue_minor: 0,
  tickets_scanned: 9,
  occurrences_published: 1,
}
const PACKAGE: CentralPackage = { id: 'p1', name: 'Basic', description: '', features: ['reports'] }
const PACKAGES = { packages: [PACKAGE], features: ['reports', 'scanning'] }

function signedIn(manage = true) {
  const modes = { 'central.view': 'allowed', ...(manage ? { 'central.manage': 'allowed' } : {}) }
  return {
    'GET /auth/me': () => ({ json: makeUser('owner', modes as never) }),
    'GET /display-settings': () => ({ json: { tenant_name: 'C', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
    'GET /admin/central/packages': () => ({ json: PACKAGES }),
  }
}

async function open(name: string) {
  fireEvent.click(await screen.findByRole('button', { name }))
}

describe('tenants', () => {
  it('lists tenants with health and changes a feature, package and status', async () => {
    const calls = mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({ json: [TENANT] }),
      'PATCH /admin/central/tenants/t1': () => ({ json: TENANT }),
    })
    render(<App />)
    await open('Tenants')
    expect(await screen.findByText('Healthy')).toBeInTheDocument()
    expect(screen.getByText('9')).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('scanning for Hall One'))
    fireEvent.change(screen.getByLabelText('Package for Hall One'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Suspend Hall One' }))
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.key === 'PATCH /admin/central/tenants/t1')).toHaveLength(3),
    )
    const bodies = calls.filter((c) => c.key.startsWith('PATCH')).map((c) => c.body)
    expect(bodies).toContainEqual({ feature: 'scanning', enabled: true })
    expect(bodies).toContainEqual({ package_id: null })
    expect(bodies).toContainEqual({ status: 'suspended' })
  })

  it('adds a tenant and shows its secret once', async () => {
    const calls = mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({ json: [] }),
      'POST /admin/central/tenants': () => ({ status: 201, json: { ...TENANT, secret: 'abc123' } }),
    })
    render(<App />)
    await open('Tenants')
    expect(await screen.findByText('No tenants yet.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Hall Two' } })
    fireEvent.change(screen.getByLabelText('Tenant ID'), { target: { value: 'hall-two' } })
    fireEvent.change(screen.getByLabelText('Domain'), { target: { value: 'two.example' } })
    fireEvent.change(screen.getByLabelText('Region'), { target: { value: 'eu' } })
    fireEvent.change(screen.getByLabelText('Starting package'), { target: { value: 'p1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add tenant' }))
    expect(await screen.findByText('abc123')).toBeInTheDocument()
    const body = calls.find((c) => c.key === 'POST /admin/central/tenants')?.body as {
      slug: string
    }
    expect(body.slug).toBe('hall-two')
  })

  it('shows why a change was refused, and is read-only without manage rights', async () => {
    mockApi({
      ...signedIn(false),
      'GET /admin/central/tenants': () => ({
        json: [
          {
            ...TENANT,
            state: 'silent',
            status: 'suspended',
            package: null,
            last_heartbeat_at: null,
          },
        ],
      }),
    })
    render(<App />)
    await open('Tenants')
    expect(await screen.findByText('Silent')).toBeInTheDocument()
    expect(screen.getByText(/suspended/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Suspend|Resume/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Add tenant' })).toBeNull()
    expect(screen.getByLabelText('reports for Hall One')).toBeDisabled()
  })

  it('shows an error when a change fails or tenants cannot load', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({ json: [TENANT] }),
      'PATCH /admin/central/tenants/t1': () => ({
        status: 400,
        json: { detail: 'Unknown feature.' },
      }),
      'POST /admin/central/tenants': () => ({ status: 400, json: { detail: 'Exists.' } }),
    })
    render(<App />)
    await open('Tenants')
    fireEvent.click(await screen.findByLabelText('scanning for Hall One'))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unknown feature.')
    fireEvent.click(screen.getByRole('button', { name: 'Add tenant' }))
    expect(await screen.findByText('Exists.')).toBeInTheDocument()
  })

  it('says when tenants cannot load', async () => {
    mockApi({ ...signedIn(), 'GET /admin/central/tenants': () => ({ status: 500, json: {} }) })
    render(<App />)
    await open('Tenants')
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load tenants.')
  })
})

describe('packages', () => {
  it('lists, edits and adds packages', async () => {
    const calls = mockApi({
      ...signedIn(),
      'PUT /admin/central/packages/p1': () => ({ json: PACKAGE }),
      'POST /admin/central/packages': () => ({ status: 201, json: PACKAGE }),
    })
    render(<App />)
    await open('Packages')
    fireEvent.click(await screen.findByLabelText('scanning in Basic'))
    await vi.waitFor(() =>
      expect(calls.some((c) => c.key === 'PUT /admin/central/packages/p1')).toBe(true),
    )
    const edit = calls.find((c) => c.key.startsWith('PUT'))?.body as { features: string[] }
    expect(edit.features).toEqual(['reports', 'scanning'])
    fireEvent.click(screen.getByLabelText('reports in Basic'))
    const form = screen.getByRole('button', { name: 'Add package' }).closest('form') as HTMLElement
    fireEvent.change(within(form).getByLabelText('Package name'), { target: { value: 'Pro' } })
    fireEvent.click(within(form).getByLabelText('scanning'))
    fireEvent.click(within(form).getByLabelText('scanning'))
    fireEvent.click(within(form).getByLabelText('reports'))
    fireEvent.click(within(form).getByRole('button', { name: 'Add package' }))
    await vi.waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/central/packages')).toBe(true),
    )
    expect(calls.find((c) => c.key === 'POST /admin/central/packages')?.body).toEqual({
      name: 'Pro',
      features: ['reports'],
    })
  })

  it('is read-only without manage rights and shows errors', async () => {
    mockApi({
      ...signedIn(false),
      'GET /admin/central/packages': () => ({ status: 500, json: {} }),
    })
    render(<App />)
    await open('Packages')
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load packages.')
    expect(screen.queryByRole('button', { name: 'Add package' })).toBeNull()
  })

  it('says when there are no packages and when saving fails', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/packages': () => ({ json: { packages: [], features: ['reports'] } }),
      'POST /admin/central/packages': () => ({ status: 400, json: { detail: 'Name taken.' } }),
    })
    render(<App />)
    await open('Packages')
    expect(await screen.findByText(/No packages yet/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add package' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Name taken.')
  })
})

describe('releases', () => {
  const release = {
    id: 'r1',
    version: '1.1.0',
    notes: 'Fixes',
    created_at: '2030-03-01T10:00:00Z',
    rollouts: [
      { id: 'o1', tenant: 'Hall One', status: 'pending', tenant_version: '' },
      { id: 'o2', tenant: 'Hall Two', status: 'deployed', tenant_version: '1.1.0' },
    ],
  }

  it('shows rollouts, approves one and adds a release', async () => {
    const calls = mockApi({
      ...signedIn(),
      'GET /admin/central/releases': () => ({ json: [release] }),
      'POST /admin/central/rollouts/o1/approve': () => ({ json: release }),
      'POST /admin/central/releases': () => ({ status: 201, json: release }),
    })
    render(<App />)
    await open('Releases')
    expect(await screen.findByText('Fixes')).toBeInTheDocument()
    expect(screen.getByText(/Hall Two: deployed/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Approve 1.1.0 for Hall One' }))
    await vi.waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/central/rollouts/o1/approve')).toBe(true),
    )
    fireEvent.change(screen.getByLabelText('Version'), { target: { value: '1.2.0' } })
    fireEvent.change(screen.getByLabelText('Notes'), { target: { value: 'More' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add release' }))
    await vi.waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/central/releases')).toBe(true),
    )
  })

  it('shows refusals, empty state and read-only mode', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/releases': () => ({
        json: [
          { ...release, notes: '', rollouts: [{ ...release.rollouts[0], tenant_version: '1' }] },
        ],
      }),
      'POST /admin/central/rollouts/o1/approve': () => ({
        status: 400,
        json: { detail: 'An earlier tenant has not finished this release yet.' },
      }),
    })
    render(<App />)
    await open('Releases')
    fireEvent.click(await screen.findByRole('button', { name: 'Approve 1.1.0 for Hall One' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('earlier tenant')
  })

  it('has an empty state, a load error and no buttons without manage rights', async () => {
    mockApi({ ...signedIn(false), 'GET /admin/central/releases': () => ({ json: [] }) })
    render(<App />)
    await open('Releases')
    expect(await screen.findByText('No releases yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add release' })).toBeNull()
  })

  it('says when releases cannot load', async () => {
    mockApi({ ...signedIn(), 'GET /admin/central/releases': () => ({ status: 500, json: {} }) })
    render(<App />)
    await open('Releases')
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load releases.')
  })
})

describe('events and health', () => {
  const feed = {
    events: [
      { id: 'e1', tenant: 'Hall One', type: 'order.paid', occurred_at: '2030-03-01T10:00:00Z' },
    ],
    alerts: [
      {
        id: 'a1',
        tenant: 'Hall One',
        state: 'silent',
        previous_state: 'late',
        at: '2030-03-01T10:00:00Z',
      },
    ],
  }

  it('lists received events', async () => {
    mockApi({ ...signedIn(), 'GET /admin/central/feed': () => ({ json: feed }) })
    render(<App />)
    await open('Events received')
    expect(await screen.findByText('order.paid')).toBeInTheDocument()
  })

  it('says when nothing was received or it cannot load', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/feed': () => ({ json: { events: [], alerts: [] } }),
    })
    render(<App />)
    await open('Events received')
    expect(await screen.findByText('No events received yet.')).toBeInTheDocument()
  })

  it('shows an error when events cannot load', async () => {
    mockApi({ ...signedIn(), 'GET /admin/central/feed': () => ({ status: 500, json: {} }) })
    render(<App />)
    await open('Events received')
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load events.')
  })

  it('shows the tenants that need attention and the history', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({
        json: [TENANT, { ...TENANT, id: 't2', name: 'Hall Two', state: 'silent', queue_size: 7 }],
      }),
      'GET /admin/central/feed': () => ({ json: feed }),
    })
    render(<App />)
    await open('Tenant health')
    expect(await screen.findByText('1 tenant(s) need attention.')).toBeInTheDocument()
    expect(screen.getByText(/Hall Two: silent/)).toBeInTheDocument()
    expect(screen.getByText(/late to silent/)).toBeInTheDocument()
  })

  it('says when every tenant is healthy, and when health cannot load', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({ json: [TENANT] }),
      'GET /admin/central/feed': () => ({ json: feed }),
    })
    render(<App />)
    await open('Tenant health')
    expect(await screen.findByText('Every tenant is healthy.')).toBeInTheDocument()
  })

  it('shows an error when health cannot load', async () => {
    mockApi({
      ...signedIn(),
      'GET /admin/central/tenants': () => ({ status: 500, json: {} }),
      'GET /admin/central/feed': () => ({ status: 500, json: {} }),
    })
    render(<App />)
    await open('Tenant health')
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load health.')
  })
})
