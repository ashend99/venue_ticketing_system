import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'
import type { Mode } from './types'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const SEAT = {
  occurrence_id: 'oc1',
  event: 'Concert',
  room: 'Hall',
  starts_at: '2030-02-01T18:00:00Z',
  total: 6,
  sold: 2,
  held: 1,
  reserved: 0,
  blocked: 0,
  free: 3,
  percent_sold: 33,
}

const TODAY = {
  tickets_sold: 2,
  tickets_cancelled: 0,
  tickets_net: 2,
  income_minor: 10000,
  income_display: 'Rs. 100.00',
  refunds_display: 'Rs. 0.00',
  net_display: 'Rs. 100.00',
}

function signedIn(modes: Record<string, Mode>) {
  const user = makeUser('manager', modes)
  return {
    'GET /auth/me': () => ({ json: user }),
    'GET /display-settings': () => ({ json: { tenant_name: 'R', time_zone: 'UTC' } }),
    'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
  }
}

describe('overview', () => {
  const overview = (today: object) => ({
    'GET /admin/reports/overview': () => ({
      json: { day: '2030-03-01', today, seats: [SEAT], attention: { refunds: 1, approvals: 2 } },
    }),
  })

  it('shows today with income for a role that may see money', async () => {
    mockApi({ ...signedIn({ 'report.view_sales': 'allowed' }), ...overview(TODAY) })
    render(<App />)
    expect(await screen.findByText('Income: Rs. 100.00')).toBeInTheDocument()
    expect(screen.getByText('Tickets sold: 2')).toBeInTheDocument()
    expect(screen.getByText('33%')).toBeInTheDocument()
    expect(screen.getByText(/1 refunds need staff · 2 approvals waiting/)).toBeInTheDocument()
  })

  it('leaves income out for box office', async () => {
    const { income_display, refunds_display, net_display, income_minor, ...counts } = TODAY
    void [income_display, refunds_display, net_display, income_minor]
    mockApi({ ...signedIn({ 'order.sell_desk': 'allowed' }), ...overview(counts) })
    render(<App />)
    expect(await screen.findByText('Tickets sold: 2')).toBeInTheDocument()
    expect(screen.queryByText(/Income/)).toBeNull()
  })

  it('says when the overview cannot load', async () => {
    mockApi({
      ...signedIn({ 'order.sell_desk': 'allowed' }),
      'GET /admin/reports/overview': () => ({ status: 500, json: {} }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load')
  })
})

describe('reports', () => {
  const sales = {
    rows: [{ ...TODAY, key: '2030-03-01', label: '2030-03-01', tickets_cancelled: 0 }],
    totals: TODAY,
  }

  async function openReports() {
    fireEvent.click(await screen.findByRole('button', { name: 'Reports' }))
    await screen.findByRole('heading', { name: 'Reports' })
  }

  const routes = (extra: Record<string, () => { status?: number; json?: unknown }> = {}) => ({
    'GET /admin/reports/overview': () => ({
      json: { day: '2030-03-01', today: TODAY, seats: [], attention: { refunds: 0, approvals: 0 } },
    }),
    'GET /admin/reports/seats': () => ({ json: [SEAT] }),
    'GET /admin/reports/exports': () => ({ json: [] }),
    'GET /admin/reports/sales': () => ({ json: sales }),
    'GET /admin/reports/desk-takings': () => ({
      json: {
        takings: [
          {
            day: '2030-03-01',
            staff: 'a@x.com',
            method: 'cash',
            count: 2,
            amount_display: 'Rs. 100.00',
          },
        ],
        channels: [],
      },
    }),
    ...extra,
  })

  it('shows sales, desk takings and seats, and regroups', async () => {
    const calls = mockApi({ ...signedIn({ 'report.view_sales': 'allowed' }), ...routes() })
    render(<App />)
    await openReports()
    expect(await screen.findByText('Total')).toBeInTheDocument()
    expect(await screen.findByText('a@x.com')).toBeInTheDocument()
    expect(screen.getByText('Cash')).toBeInTheDocument()
    expect(screen.getByText('Concert · 1 Feb 2030, 18:00')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Group by'), { target: { value: 'tier' } })
    await vi.waitFor(() =>
      expect(calls.some((c) => c.key.startsWith('GET /admin/reports/sales?group=tier'))).toBe(true),
    )
  })

  it('shows a message when sales cannot load', async () => {
    mockApi({
      ...signedIn({ 'report.view_sales': 'allowed' }),
      ...routes({
        'GET /admin/reports/sales': () => ({ status: 400, json: { detail: 'Bad range.' } }),
      }),
    })
    render(<App />)
    await openReports()
    expect(await screen.findByRole('alert')).toHaveTextContent('Bad range.')
  })

  it('leaves out money and exports for box office, but shows seats', async () => {
    mockApi({ ...signedIn({ 'order.sell_desk': 'allowed' }), ...routes() })
    render(<App />)
    await openReports()
    expect(await screen.findByText('Concert · 1 Feb 2030, 18:00')).toBeInTheDocument()
    expect(screen.queryByText('Sales')).toBeNull()
    expect(screen.queryByText('Exports')).toBeNull()
  })

  it('asks for an export and lists it with a download link', async () => {
    let jobs: object[] = []
    const calls = mockApi({
      ...signedIn({ 'report.view_sales': 'allowed', 'report.export': 'allowed' }),
      ...routes({
        'GET /admin/reports/exports': () => ({ json: jobs }),
        'POST /admin/reports/exports': () => {
          jobs = [
            {
              id: 'j1',
              kind: 'contacts',
              date_from: 'a',
              date_to: 'b',
              status: 'ready',
              filename: 'contacts.csv',
              expires_at: null,
            },
          ]
          return { status: 201, json: jobs[0] }
        },
      }),
    })
    render(<App />)
    await openReports()
    fireEvent.change(await screen.findByLabelText('What to export'), {
      target: { value: 'contacts' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^Export/ }))
    const link = await screen.findByRole('link', { name: 'Download contacts.csv' })
    expect(link).toHaveAttribute('href', '/api/v1/admin/reports/exports/j1/download')
    const body = calls.find((c) => c.key === 'POST /admin/reports/exports')?.body as {
      kind: string
    }
    expect(body.kind).toBe('contacts')
  })

  it('shows why an export was refused', async () => {
    mockApi({
      ...signedIn({ 'report.view_sales': 'allowed', 'report.export': 'allowed' }),
      ...routes({
        'POST /admin/reports/exports': () => ({ status: 403, json: { detail: 'Needs approval.' } }),
      }),
    })
    render(<App />)
    await openReports()
    fireEvent.click(await screen.findByRole('button', { name: /^Export/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Needs approval.')
  })
})
