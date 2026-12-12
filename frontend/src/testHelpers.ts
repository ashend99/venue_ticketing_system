import { vi } from 'vitest'

import type { Mode, User } from './types'

type Handler = (body: unknown) => { status?: number; json?: unknown }

/** Replace fetch with a router keyed by "METHOD /path". Unknown routes fail the test. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: { key: string; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${url.replace('/api/v1', '')}`
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ key, body })
      const handler =
        // A route without a query string answers any query (for date ranges and filters).
        routes[key] ??
        routes[key.split('?')[0]] ??
        (key.endsWith('/auth/csrf') ? () => ({ status: 204 }) : undefined)
      if (!handler) throw new Error(`Unexpected request: ${key}`)
      const { status = 200, json } = handler(body)
      const text = json === undefined ? '' : JSON.stringify(json)
      return { ok: status < 400, status, text: async () => text } as Response
    }),
  )
  return calls
}

export function makeUser(role: string, overrides: Record<string, Mode> = {}): User {
  return {
    id: 'u1',
    email: `${role}@example.com`,
    name: '',
    second_step_required: role !== 'box_office',
    role: { key: role, name: role === 'owner' ? 'Owner' : 'Box office' },
    permissions: { 'staff.manage': 'not_allowed', 'role.manage': 'not_allowed', ...overrides },
  }
}
