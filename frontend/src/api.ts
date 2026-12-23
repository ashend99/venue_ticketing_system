/** A small fetch wrapper for the backend: same-origin cookies plus the CSRF header. */

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body: unknown = null,
  ) {
    super(message)
  }
}

function cookie(name: string): string {
  const match = document.cookie.split('; ').find((part) => part.startsWith(`${name}=`))
  return match ? decodeURIComponent(match.split('=')[1]) : ''
}

let csrfReady = false

let sessionEndedHandler: (() => void) | null = null

/** Registers what to do when the server says the staff session is over. Returns an undo. */
export function onSessionEnded(handler: () => void): () => void {
  sessionEndedHandler = handler
  return () => {
    if (sessionEndedHandler === handler) sessionEndedHandler = null
  }
}

/** True when the answer means "you are not signed in (any more)", not "you may not do this". */
function isSignedOut(status: number, data: unknown): boolean {
  const detail = data && typeof data === 'object' && 'detail' in data ? String(data.detail) : ''
  return status === 401 || (status === 403 && detail.startsWith('Authentication credentials'))
}

async function ensureCsrf(): Promise<void> {
  if (csrfReady || cookie('csrftoken')) {
    csrfReady = true
    return
  }
  await fetch('/api/v1/auth/csrf', { credentials: 'same-origin' })
  csrfReady = true
}

/** Call the API. Throws ApiError for any non-2xx answer, with the server's message if any. */
export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const writes = method !== 'GET'
  if (writes) await ensureCsrf()
  const response = await fetch(`/api/v1${path}`, {
    method,
    credentials: 'same-origin',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(writes ? { 'X-CSRFToken': cookie('csrftoken') } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await response.text()
  const data = text ? JSON.parse(text) : null
  if (!response.ok) {
    // Sign-in attempts and the first "who am I" check are expected to be refused.
    if (isSignedOut(response.status, data) && !path.startsWith('/auth/')) sessionEndedHandler?.()
    const message =
      (data && typeof data === 'object' && 'detail' in data && String(data.detail)) ||
      'Something went wrong. Please try again.'
    throw new ApiError(response.status, message, data)
  }
  return data as T
}

/** Reset the cached CSRF state. For tests. */
export function resetApiState(): void {
  csrfReady = false
}
