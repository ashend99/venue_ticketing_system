import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

// The real viewer needs WebGL and a large 3D engine; a stand-in shows what it was given.
vi.mock('./seatmap/SeatViewer3D', () => ({
  default: ({
    chosen,
    statusByKey,
    onToggle,
  }: {
    chosen: string[]
    statusByKey: Map<string, string>
    onToggle: (key: string) => void
  }) => (
    <button type="button" onClick={() => onToggle('A1')}>
      3D viewer, {statusByKey.size} left out, looking at {chosen.join(',') || 'nothing'}
    </button>
  ),
}))

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const layout = (over = {}) => ({
  id: 'l1',
  name: 'Full house',
  kind: 'fixed',
  seat_count: 4,
  used_seat_count: 4,
  out_of_service_count: 0,
  accepted: false,
  locked: false,
  copied_from: null,
  ...over,
})

const room = (over = {}) => ({
  id: 'r1',
  name: 'Hall 1',
  gap_minutes: 0,
  model: 'auditorium',
  layouts: [layout()],
  ...over,
})

const tree = (rooms: object[] = [room()]) => ({
  levels: {},
  models: [{ key: 'auditorium', name: 'Auditorium', folder: 'auditorium' }],
  locations: rooms.length ? [{ id: 'p1', name: 'Main', address: '', rooms }] : [],
})

const seats = {
  model: { url: '/hall.glb' },
  sections: [{ key: 'front', name: 'Front' }],
  seats: ['A1', 'A2', 'B1', 'B2'].map((key, i) => ({
    seat_key: key,
    section: 'front',
    row: key[0],
    number: key[1],
    x: i,
    y: 0.6,
    z: 0,
    used: true,
  })),
}

const routes = (current: () => object = () => tree()) => ({
  'GET /auth/me': () => ({ json: makeUser('owner', { 'layout.manage': 'allowed' }) }),
  'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
  'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
  'GET /admin/approvals': () => ({ json: [] }),
  'GET /admin/venues': () => ({ json: current() }),
  'GET /admin/models/folders/auditorium': () => ({ json: seats }),
  'GET /admin/layouts/l1': () => ({ json: seats }),
})

async function goToRooms() {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Rooms' }))
}

async function openRoom() {
  await goToRooms()
  fireEvent.click(await screen.findByRole('button', { name: 'Open Hall 1' }))
}

async function openLayout() {
  await openRoom()
  fireEvent.click(await screen.findByRole('button', { name: 'Open Full house' }))
  await screen.findByRole('button', { name: 'Seat A1' })
}

const sent = (calls: { key: string; body?: unknown }[], key: string) =>
  calls.find((c) => c.key === key)?.body

describe('rooms', () => {
  it('adds a first room with a model, showing its seats, and opens it', async () => {
    let added = false
    const calls = mockApi({
      ...routes(() => tree(added ? [room({ layouts: [] })] : [])),
      'POST /admin/rooms': () => {
        added = true
        return { status: 201, json: { id: 'r1' } }
      },
    })
    await goToRooms()
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Room name'), { target: { value: 'Hall 1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add room' }))
    expect(await screen.findByText('No layouts yet.')).toBeInTheDocument()
    expect(sent(calls, 'POST /admin/rooms')).toEqual({ name: 'Hall 1', model: 'auditorium' })
  })

  it('lists rooms, and asks before deleting one', async () => {
    const calls = mockApi({
      ...routes(() => tree([room(), room({ id: 'r2', name: 'Hall 2', model: '', layouts: [] })])),
      'DELETE /admin/rooms/r2': () => ({ status: 204 }),
    })
    await goToRooms()
    const table = await screen.findByRole('table', { name: 'Rooms' })
    expect(within(table).getByText('Auditorium')).toBeInTheDocument()
    expect(within(table).getByText('0 layouts')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'New room' }))
    fireEvent.change(screen.getByLabelText('Room model'), { target: { value: 'auditorium' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    fireEvent.click(screen.getByRole('button', { name: 'Delete Hall 2' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /delete/i }))
    await waitFor(() => expect(calls.some((c) => c.key === 'DELETE /admin/rooms/r2')).toBe(true))
  })

  it('adds a layout to a room, whose page has no room settings', async () => {
    const calls = mockApi({
      ...routes(),
      'POST /admin/layouts': () => ({ status: 201, json: layout() }),
    })
    await openRoom()
    expect(await screen.findByRole('button', { name: 'Seat A1' })).toBeDisabled()
    expect(screen.queryByLabelText('Room name')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('New layout name'), { target: { value: 'Half' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add layout' }))
    expect(await screen.findByRole('heading', { name: 'Full house' })).toBeInTheDocument()
    expect(sent(calls, 'POST /admin/layouts')).toEqual({ room: 'r1', name: 'Half' })
  })

  it('renames a room from the rooms list', async () => {
    const calls = mockApi({ ...routes(), 'PATCH /admin/rooms/r1': () => ({ json: {} }) })
    await goToRooms()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Hall 1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    fireEvent.click(screen.getByRole('button', { name: 'Edit Hall 1' }))
    // The model is fixed once the room has layouts.
    expect(screen.queryByLabelText('Room model')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Room name'), { target: { value: 'Studio' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save room' }))
    await waitFor(() => expect(sent(calls, 'PATCH /admin/rooms/r1')).toEqual({ name: 'Studio' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Room saved.')
  })

  it('lets a room without a model choose one, and offers no layouts until it has', async () => {
    const calls = mockApi({
      ...routes(() => tree([room({ model: '', layouts: [] })])),
      'PATCH /admin/rooms/r1': () => ({ json: {} }),
    })
    await openRoom()
    expect(screen.queryByLabelText('New layout name')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Back to rooms/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Hall 1' }))
    fireEvent.change(screen.getByLabelText('Room model'), { target: { value: 'auditorium' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save room' }))
    await waitFor(() =>
      expect(sent(calls, 'PATCH /admin/rooms/r1')).toEqual({
        name: 'Hall 1',
        model: 'auditorium',
      }),
    )
  })

  it('says so when a room is not there', async () => {
    window.location.hash = '#/rooms/nope'
    mockApi(routes())
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be found')
    fireEvent.click(screen.getByRole('button', { name: /Back to rooms/ }))
    expect(await screen.findByRole('table', { name: 'Rooms' })).toBeInTheDocument()
  })
})

const dialog = () => within(screen.getByRole('dialog'))
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const agree = (name: string) => fireEvent.click(dialog().getByRole('button', { name }))

const saveRoutes = {
  'PUT /admin/layouts/l1/unused': () => ({ json: layout() }),
  'POST /admin/layouts/l1/accept': () => ({ json: layout() }),
}

describe("a room's layouts table", () => {
  it('renames and copies a layout', async () => {
    const calls = mockApi({
      ...routes(),
      'PATCH /admin/layouts/l1': () => ({ json: layout() }),
      'POST /admin/layouts/l1/copy': () => ({ status: 201, json: layout() }),
    })
    await openRoom()
    press('Rename Full house')
    press('Cancel')
    press('Rename Full house')
    fireEvent.change(screen.getByLabelText('New name for Full house'), {
      target: { value: 'Late show' },
    })
    press('Save name')
    await waitFor(() =>
      expect(sent(calls, 'PATCH /admin/layouts/l1')).toEqual({ name: 'Late show' }),
    )
    press('Copy Full house')
    await waitFor(() =>
      expect(calls.some((c) => c.key === 'POST /admin/layouts/l1/copy')).toBe(true),
    )
  })

  it('asks before deleting, and shows why the server refused', async () => {
    let refuse = true
    const calls = mockApi({
      ...routes(),
      'DELETE /admin/layouts/l1': () =>
        refuse
          ? { status: 400, json: { detail: 'This layout is used by an event date.' } }
          : { status: 204 },
    })
    await openRoom()
    press('Delete Full house')
    agree('Keep it')
    press('Delete Full house')
    agree('Yes, delete')
    expect(await screen.findByRole('alert')).toHaveTextContent('used by an event date')
    refuse = false
    press('Delete Full house')
    agree('Yes, delete')
    expect(await screen.findByRole('status')).toHaveTextContent('Layout deleted.')
    expect(calls.filter((c) => c.key === 'DELETE /admin/layouts/l1')).toHaveLength(2)
  })
})

describe("a layout's seating", () => {
  it('has only the seats on its page, and saves and confirms after asking', async () => {
    const calls = mockApi({ ...routes(), ...saveRoutes })
    await openLayout()
    expect(screen.queryByRole('button', { name: /Delete|Copy|Rename/ })).not.toBeInTheDocument()
    press('Seat A1')
    expect(screen.getByRole('button', { name: 'Seat A1 left out' })).toBeInTheDocument()
    // A row with one seat out goes out entirely; pressing again puts it all back.
    press('Row B')
    press('Row A')
    press('Row A')
    expect(screen.getByText('2 of 4 seats used')).toBeInTheDocument()
    // The 3D view shows the same seats, and remembers which one is being looked at.
    press('3D view')
    fireEvent.click(await screen.findByRole('button', { name: /3D viewer, 2 left out/ }))
    expect(screen.getByRole('button', { name: /looking at A1/ })).toBeInTheDocument()
    press('2D map')
    press('Save seats')
    agree('Not yet')
    expect(calls.some((c) => c.key.startsWith('PUT'))).toBe(false)
    press('Save seats')
    agree('Yes, save')
    expect(await screen.findByRole('status')).toHaveTextContent('Seating saved and confirmed.')
    expect(sent(calls, 'PUT /admin/layouts/l1/unused')).toEqual({ seat_keys: ['B1', 'B2'] })
    expect(calls.some((c) => c.key === 'POST /admin/layouts/l1/accept')).toBe(true)
  })

  it('stays locked until Edit seats, then can be saved without any change', async () => {
    const calls = mockApi({
      ...routes(() => tree([room({ layouts: [layout({ accepted: true })] })])),
      ...saveRoutes,
    })
    await openLayout()
    expect(screen.getByRole('button', { name: 'Seat A1' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save seats' })).not.toBeInTheDocument()
    press('Edit seats')
    press('Cancel')
    press('Edit seats')
    press('Save seats')
    agree('Yes, save')
    expect(await screen.findByRole('button', { name: 'Edit seats' })).toBeInTheDocument()
    expect(sent(calls, 'PUT /admin/layouts/l1/unused')).toEqual({ seat_keys: [] })
  })

  it('asks before leaving with unsaved changes', async () => {
    mockApi(routes())
    await openLayout()
    press('Seat A1')
    press(/Back to Hall 1/)
    agree('Stay')
    expect(screen.getByRole('button', { name: 'Seat A1 left out' })).toBeInTheDocument()
    // The menu is guarded too.
    press('Rooms')
    agree('Discard changes')
    expect(await screen.findByRole('table', { name: 'Rooms' })).toBeInTheDocument()
  })

  it("asks when the browser's own Back would lose changes", async () => {
    mockApi(routes())
    await openLayout()
    press('Seat A1')
    const here = window.location.hash
    window.location.hash = '#/rooms'
    expect(await screen.findByRole('dialog')).toHaveTextContent('not been saved')
    expect(window.location.hash).toBe(here)
    agree('Discard changes')
    expect(await screen.findByRole('table', { name: 'Rooms' })).toBeInTheDocument()
    // Closing the tab warns only while there is something unsaved.
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
  })

  it('moves to the copy when saving makes one', async () => {
    let copied = false
    mockApi({
      ...routes(() =>
        tree([
          room({
            layouts: copied
              ? [layout({ locked: true }), layout({ id: 'l2', name: 'Full house (copy)' })]
              : [layout({ locked: true })],
          }),
        ]),
      ),
      'PUT /admin/layouts/l1/unused': () => {
        copied = true
        return { json: layout({ id: 'l2' }) }
      },
      'POST /admin/layouts/l2/accept': () => ({ json: layout({ id: 'l2' }) }),
      'GET /admin/layouts/l2': () => ({ json: seats }),
    })
    await openLayout()
    expect(screen.getByText(/makes a copy/)).toBeInTheDocument()
    press('Seat A1')
    press('Save seats')
    agree('Yes, save')
    expect(await screen.findByRole('heading', { name: 'Full house (copy)' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
