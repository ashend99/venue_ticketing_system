import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const OWNER = makeUser('owner', {
  'event.manage': 'allowed',
  'layout.manage': 'allowed',
  'order.view': 'allowed',
})

const draftDate = {
  id: 'o1',
  room: 'Hall',
  location: 'Main',
  layout_id: 'l1',
  starts_at: '2030-02-01T18:00:00Z',
  ends_at: '2030-02-01T20:00:00Z',
  public_sales_open_at: '2029-12-01T09:00:00Z',
  sale_status: 'draft',
  status: 'draft',
  problems: [],
  clashes: [],
}

const gala = {
  id: 'e1',
  name: 'Gala',
  description: 'A night out',
  image_url: '',
  sales_open_at: null,
  default_layout_id: 'l1',
  tiers: [
    { id: 't1', name: 'Front', amount_minor: 5000, amount_display: 'Rs. 50.00' },
    { id: 't2', name: 'Child', amount_minor: 2000, amount_display: 'Rs. 20.00' },
  ],
  section_prices: {},
  occurrences: [draftDate],
}

const routes = () => ({
  'GET /auth/me': () => ({ json: OWNER }),
  'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
  'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
  'GET /admin/approvals': () => ({ json: [] }),
  'GET /admin/events': () => ({ json: [gala] }),
  'GET /admin/price-templates': () => ({ json: [] }),
  'GET /admin/venues': () => ({ json: { levels: {}, locations: [] } }),
  'GET /layouts/l1': () => ({
    json: {
      id: 'l1',
      name: 'Hall plan',
      sections: [
        { key: 'A', name: 'Main' },
        { key: 'B', name: 'Balcony' },
        { key: 'C', name: 'Empty' },
      ],
      seats: [
        { seat_key: 'A1', section: 'A' },
        { seat_key: 'B1', section: 'B' },
      ],
    },
  }),
})

describe('dashboard theme', () => {
  it('is picked at the foot of the menu and remembered', async () => {
    mockApi(routes())
    render(<App />)
    const picker = await screen.findByRole('combobox', { name: 'Theme' })
    expect(picker).toHaveValue('light')
    fireEvent.change(picker, { target: { value: 'dark' } })
    expect(picker).toHaveValue('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    window.localStorage.clear()
    delete document.documentElement.dataset.theme
  })
})

describe('moving around', () => {
  it('opens an event on its own page, goes back to the list, and keeps its place in the address', async () => {
    mockApi(routes())
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Gala' }))
    expect(await screen.findByRole('heading', { name: 'Gala' })).toBeInTheDocument()
    expect(window.location.hash).toBe('#/events/e1')

    fireEvent.click(screen.getByRole('button', { name: /Back to events/ }))
    expect(await screen.findByRole('heading', { name: 'Events' })).toBeInTheDocument()
    expect(window.location.hash).toBe('#/events')
  })

  it('follows the browser back button and a pasted address', async () => {
    window.location.hash = '#/events/e1'
    mockApi(routes())
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Gala' })).toBeInTheDocument()

    window.location.hash = '#/events'
    window.dispatchEvent(new HashChangeEvent('hashchange'))
    expect(await screen.findByRole('heading', { name: 'Events' })).toBeInTheDocument()
  })

  it('says so when an address points at an event that does not exist', async () => {
    window.location.hash = '#/events/missing'
    mockApi(routes())
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be found')
    fireEvent.click(screen.getByRole('button', { name: /Back to events/ }))
    expect(await screen.findByRole('heading', { name: 'Events' })).toBeInTheDocument()
  })

  it('groups the menu under headings', async () => {
    mockApi(routes())
    render(<App />)
    await screen.findByRole('button', { name: 'Events' })
    expect(screen.getByText('Manage')).toBeInTheDocument()
    expect(screen.getByText('Selling')).toBeInTheDocument()
  })
})

describe('changing what already exists', () => {
  async function openGala() {
    window.location.hash = '#/events/e1'
    await screen.findByRole('heading', { name: 'Gala' })
  }

  it('changes a price, a time and the details, and deletes a draft date', async () => {
    const calls = mockApi({
      ...routes(),
      'PATCH /admin/tiers/t1': () => ({ json: {} }),
      'PATCH /admin/occurrences/o1': () => ({ json: {} }),
      'PATCH /admin/events/e1': () => ({ json: {} }),
      'DELETE /admin/occurrences/o1': () => ({ status: 204 }),
    })
    render(<App />)
    await openGala()

    fireEvent.click(screen.getByRole('button', { name: 'Change price of Front' }))
    fireEvent.change(screen.getByLabelText('New amount for Front'), { target: { value: '60' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save price' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/tiers/t1')?.body).toEqual({
        amount_minor: 6000,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Change time' }))
    fireEvent.change(screen.getByLabelText('New start'), { target: { value: '2030-03-01T10:00' } })
    fireEvent.change(screen.getByLabelText('New end'), { target: { value: '2030-03-01T12:00' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save time' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'PATCH /admin/occurrences/o1')).toBe(true),
    )

    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'New text' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save details' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/events/e1')?.body).toMatchObject({
        description: 'New text',
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Yes, delete' }))
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'DELETE /admin/occurrences/o1')).toBe(true),
    )
  })

  it('does not delete a date when the person says no, and can cancel an edit', async () => {
    const calls = mockApi(routes())
    render(<App />)
    await openGala()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Keep it' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.key.startsWith('DELETE'))).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: 'Change price of Front' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('New amount for Front')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Change time' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('New start')).not.toBeInTheDocument()
  })
})

describe('dates for continuous events and deleting events', () => {
  async function openGala() {
    window.location.hash = '#/events/e1'
    await screen.findByRole('heading', { name: 'Gala' })
  }

  it('repeats showtimes over a range of days and counts what it will create', async () => {
    const calls = mockApi({
      ...routes(),
      'POST /admin/events/e1/bulk-schedule': () => ({ status: 201, json: { created: 6 } }),
    })
    render(<App />)
    await openGala()
    fireEvent.click(screen.getByRole('button', { name: 'Add more dates' }))
    fireEvent.click(screen.getByLabelText('Repeat over several days'))
    expect(screen.getByRole('button', { name: 'Add showings' })).toBeDisabled()

    // 2 Mondays-to-Wednesdays... pick a Monday 2030-03-04 to Wednesday 2030-03-06: 3 days.
    fireEvent.change(screen.getByLabelText('First day'), { target: { value: '2030-03-04' } })
    fireEvent.change(screen.getByLabelText('Last day'), { target: { value: '2030-03-06' } })
    fireEvent.change(screen.getByLabelText(/Show times each day/), {
      target: { value: '10:00, 14:30' },
    })
    expect(screen.getByRole('button', { name: 'Add 6 showings' })).toBeEnabled()

    // Untick Tuesday: 2 days left.
    fireEvent.click(screen.getByLabelText('Tue'))
    expect(screen.getByRole('button', { name: 'Add 4 showings' })).toBeEnabled()
    fireEvent.click(screen.getByLabelText('Tue'))

    fireEvent.change(screen.getByLabelText(/Show times each day/), {
      target: { value: '10:00, soon' },
    })
    expect(screen.getByText(/Not a time: soon/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add .*showings/ })).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Show times each day/), {
      target: { value: '10:00, 14:30' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Add 6 showings' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'POST /admin/events/e1/bulk-schedule')?.body).toEqual({
        days: ['2030-03-04', '2030-03-05', '2030-03-06'],
        start_times: ['10:00', '14:30'],
        duration_minutes: 120,
      }),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('6 showings added as drafts')
  })

  it('publishes every draft at once and reports what could not be published', async () => {
    const second = { ...draftDate, id: 'o2', starts_at: '2030-02-02T18:00:00Z' }
    const withTwo = { ...gala, occurrences: [draftDate, second] }
    mockApi({
      ...routes(),
      'GET /admin/events': () => ({ json: [withTwo] }),
      'POST /admin/events/e1/publish-all': () => ({
        json: { published: 1, failed: { o2: 'No price is set for: Back.' } },
      }),
    })
    render(<App />)
    await openGala()
    fireEvent.click(screen.getByRole('button', { name: 'Publish all 2 drafts' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      '1 published. Not published: No price',
    )
  })

  it('deletes a whole event from the table after a popup, and shows why it is refused', async () => {
    let refuse = true
    const calls = mockApi({
      ...routes(),
      'DELETE /admin/events/e1': () =>
        refuse
          ? { status: 400, json: { detail: 'This event has dates that were published.' } }
          : { status: 204 },
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Gala' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('cannot be undone')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep it' }))
    expect(calls.some((c) => c.key.startsWith('DELETE'))).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: 'Delete Gala' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Yes, delete' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('were published')

    refuse = false
    fireEvent.click(screen.getByRole('button', { name: 'Delete Gala' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Yes, delete' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Deleted Gala.')
  })

  it('closes the popup with the Escape key', async () => {
    mockApi(routes())
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Events' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Gala' }))
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('price by section', () => {
  it('lists each section, says how many lack a price, and saves the choices', async () => {
    const calls = mockApi({
      ...routes(),
      'PUT /admin/events/e1/section-prices': () => ({ json: {} }),
    })
    render(<App />)
    window.location.hash = '#/events/e1'
    expect(await screen.findByText(/2 sections have no price yet/)).toBeInTheDocument()

    const main = within(screen.getByRole('group', { name: 'Main' }))
    const balcony = within(screen.getByRole('group', { name: 'Balcony' }))
    // Main offers both prices (Front is the default); Balcony only Front.
    fireEvent.click(main.getByLabelText(/Front/))
    fireEvent.click(main.getByLabelText(/Child/))
    fireEvent.click(balcony.getByLabelText(/Front/))
    fireEvent.click(screen.getByRole('button', { name: 'Save section prices' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PUT /admin/events/e1/section-prices')?.body).toEqual({
        layout: 'l1',
        assignments: { A: ['t1', 't2'], B: ['t1'] },
      }),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('Section prices saved.')
  })

  it('asks for a price first when the event has none, and shows when all are set', async () => {
    mockApi({
      ...routes(),
      'GET /admin/events': () => ({ json: [{ ...gala, tiers: [] }] }),
    })
    const { unmount } = render(<App />)
    window.location.hash = '#/events/e1'
    expect(await screen.findByText(/Add a price above first/)).toBeInTheDocument()
    unmount()

    mockApi({
      ...routes(),
      'GET /admin/events': () => ({
        json: [{ ...gala, section_prices: { 'l1:A': ['t1'], 'l1:B': ['t1'] } }],
      }),
    })
    render(<App />)
    expect(await screen.findByText(/Every section has a price/)).toBeInTheDocument()
  })
})

describe('default prices', () => {
  const adult = { id: 'p1', name: 'Adult', amount_minor: 5000, amount_display: 'Rs. 50.00' }

  it('lists, adds, changes and deletes the prices new events start with', async () => {
    let templates = [adult]
    const calls = mockApi({
      ...routes(),
      'GET /admin/price-templates': () => ({ json: templates }),
      'POST /admin/price-templates': () => {
        templates = [...templates, { ...adult, id: 'p2', name: 'Child', amount_minor: 2000 }]
        return { status: 201, json: {} }
      },
      'PATCH /admin/tiers/p1': () => ({ json: {} }),
      'DELETE /admin/tiers/p1': () => {
        templates = templates.filter((t) => t.id !== 'p1')
        return { status: 204, json: null }
      },
    })
    render(<App />)
    expect(await screen.findByText('Adult')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Price name'), { target: { value: 'Child' } })
    fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '20' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add default price' }))
    expect(await screen.findByText('Child')).toBeInTheDocument()
    expect(calls.find((c) => c.key === 'POST /admin/price-templates')?.body).toEqual({
      name: 'Child',
      amount_minor: 2000,
    })

    fireEvent.click(screen.getByRole('button', { name: 'Change default price of Adult' }))
    fireEvent.change(screen.getByLabelText('New amount for Adult'), { target: { value: '60' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save price' }))
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/tiers/p1')?.body).toEqual({
        amount_minor: 6000,
      }),
    )

    fireEvent.click(screen.getByRole('button', { name: 'Delete default price Adult' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, delete' }))
    await waitFor(() => expect(screen.queryByText('Adult')).not.toBeInTheDocument())
  })

  it('deletes an unused price on an event after a popup', async () => {
    const calls = mockApi({
      ...routes(),
      'DELETE /admin/tiers/t2': () => ({ status: 204, json: null }),
    })
    render(<App />)
    window.location.hash = '#/events/e1'
    fireEvent.click(await screen.findByRole('button', { name: 'Delete price Child' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Yes, delete' }))
    await waitFor(() => expect(calls.some((c) => c.key === 'DELETE /admin/tiers/t2')).toBe(true))
  })
})
