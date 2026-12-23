import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { resetApiState } from './api'
import { makeUser, mockApi } from './testHelpers'

vi.mock('./seatmap/SeatViewer3D', () => ({ default: () => <p>3D viewer</p> }))

afterEach(() => {
  vi.unstubAllGlobals()
  resetApiState()
})

const model = (over = {}) => ({
  id: 'm1',
  name: 'Auditorium',
  folder: 'auditorium',
  seat_count: 150,
  room_count: 1,
  ...over,
})

const seats = {
  model: { url: '/hall.glb' },
  sections: [{ key: 'all', name: 'All' }],
  seats: [{ seat_key: 'A1', section: 'all', row: 'A', number: '1', x: 0, y: 0, z: 0 }],
}

const routes = (list: () => object) => ({
  'GET /auth/me': () => ({ json: makeUser('owner', { 'layout.manage': 'allowed' }) }),
  'GET /display-settings': () => ({ json: { tenant_name: 'Riverside', time_zone: 'UTC' } }),
  'GET /admin/approvals?scope=to_decide': () => ({ json: [] }),
  'GET /admin/approvals': () => ({ json: [] }),
  'GET /admin/models': () => ({ json: list() }),
  'GET /admin/models/folders/studio': () => ({ json: seats }),
  'GET /admin/models/folders/screen': () => ({ json: seats }),
})

async function openModels() {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Models' }))
}

const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

describe('the Models page', () => {
  it('registers a folder under the name that was typed', async () => {
    const calls = mockApi({
      ...routes(() => ({ registered: [], unregistered: ['screen', 'studio'] })),
      'POST /admin/models': () => ({ status: 201, json: model() }),
    })
    await openModels()
    fireEvent.change(await screen.findByLabelText('Model folder'), { target: { value: 'studio' } })
    expect(await screen.findByText('1 seats found.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Register model' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Model name'), { target: { value: ' Screen 2 ' } })
    press('Register model')
    expect(await screen.findByRole('status')).toHaveTextContent('Model registered.')
    expect(calls.find((c) => c.key === 'POST /admin/models')?.body).toEqual({
      name: 'Screen 2',
      folder: 'studio',
    })
  })

  it('renames and removes registered models, showing why one cannot go', async () => {
    let refuse = true
    const calls = mockApi({
      ...routes(() => ({
        registered: [model(), model({ id: 'm2', name: 'Old', folder: 'old', seat_count: null })],
        unregistered: [],
      })),
      'PATCH /admin/models/m1': () => ({ json: model() }),
      'DELETE /admin/models/m1': () =>
        refuse ? { status: 400, json: { detail: 'A room uses this model.' } } : { status: 204 },
    })
    await openModels()
    expect(await screen.findByText(/nothing new to register/)).toBeInTheDocument()
    expect(screen.getByText('Files cannot be read')).toBeInTheDocument()
    press('Rename Auditorium')
    press('Cancel')
    press('Rename Auditorium')
    fireEvent.change(screen.getByLabelText('New name for Auditorium'), {
      target: { value: 'Main hall' },
    })
    press('Save name')
    await waitFor(() =>
      expect(calls.find((c) => c.key === 'PATCH /admin/models/m1')?.body).toEqual({
        name: 'Main hall',
      }),
    )
    const agree = (name: string) =>
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }))
    press('Remove Auditorium')
    agree('Keep it')
    press('Remove Auditorium')
    agree('Yes, remove')
    expect(await screen.findByRole('alert')).toHaveTextContent('A room uses this model.')
    refuse = false
    press('Remove Auditorium')
    agree('Yes, remove')
    expect(await screen.findByRole('status')).toHaveTextContent('Model removed.')
  })

  it('will not add a room before a model is registered', async () => {
    mockApi({
      ...routes(() => ({ registered: [], unregistered: [] })),
      'GET /admin/venues': () => ({ json: { levels: {}, models: [], locations: [] } }),
    })
    render(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Rooms' }))
    expect(await screen.findByText(/Register a model under Models/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add room' })).toBeDisabled()
  })
})
