import jsQR from 'jsqr'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'

import { formatDateTime } from './format'

const TOKEN_KEY = 'scanner_token'
const SCAN_EVERY_MS = 250
const SAME_CODE_PAUSE_MS = 3000

interface ScanShowing {
  id: string
  event: string
  room: string
  location: string
  starts_at: string
  ends_at: string
}

interface ScanAnswer {
  result: 'accepted' | 'refused'
  reason?: string
  message?: string
  seat_key?: string
  event?: string
  starts_at?: string
  used_at?: string
  used_where?: string
  opens_at?: string
}

class SignedOut extends Error {}

/** A call with the device token. A refused token means the device was revoked. */
async function call<T>(method: string, path: string, token: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    method,
    headers: {
      Accept: 'application/json',
      Authorization: `Device ${token}`,
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (response.status === 401) throw new SignedOut()
  const text = await response.text()
  const data = text ? JSON.parse(text) : null
  if (!response.ok) throw new Error(data?.detail ?? 'Something went wrong.')
  return data as T
}

/** What a refusal means, in words for the door. */
function refusal(answer: ScanAnswer, zone: string): string {
  const parts = [answer.message ?? 'Refused.']
  if (answer.reason === 'wrong_showing' && answer.event && answer.starts_at)
    parts.push(`It is for ${answer.event}, ${formatDateTime(answer.starts_at, zone)}.`)
  if (answer.reason === 'already_used' && answer.used_at)
    parts.push(`First used ${formatDateTime(answer.used_at, zone)} (${answer.used_where}).`)
  if (answer.reason === 'entry_not_open' && answer.opens_at)
    parts.push(`Opens ${formatDateTime(answer.opens_at, zone)}.`)
  return parts.join(' ')
}

/**
 * The page door staff open on a phone: pair once, choose the showing, point the camera at a
 * ticket. It needs no sign-in; the paired device token is kept on the device.
 */
export default function ScannerPage() {
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) ?? '')
  const [code, setCode] = useState('')
  const [showings, setShowings] = useState<ScanShowing[]>([])
  const [showingId, setShowingId] = useState('')
  const [answer, setAnswer] = useState<ScanAnswer | null>(null)
  const [typed, setTyped] = useState('')
  const [error, setError] = useState('')
  const videoRef = useRef<HTMLVideoElement>(null)
  const lastRead = useRef({ text: '', at: 0 })
  // The device's own time zone is used on the door; tickets show local times.
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone

  const signOut = useCallback(() => {
    localStorage.removeItem(TOKEN_KEY)
    setToken('')
    setError('This scanner is no longer paired. Ask for a new code.')
  }, [])

  const pair = async (event: FormEvent) => {
    event.preventDefault()
    setError('')
    const response = await fetch('/api/v1/scanner/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code }),
    })
    const data = JSON.parse(await response.text())
    if (!response.ok) {
      setError(data.detail ?? 'Could not pair.')
      return
    }
    localStorage.setItem(TOKEN_KEY, data.token)
    setToken(data.token)
  }

  useEffect(() => {
    if (!token) return
    call<ScanShowing[]>('GET', '/scan/occurrences', token).then(
      (rows) => {
        setShowings(rows)
        // The next showing is preselected, so most scans need no choice at all.
        if (rows.length > 0) setShowingId((current) => current || rows[0].id)
      },
      (caught) => (caught instanceof SignedOut ? signOut() : setError('Could not load showings.')),
    )
  }, [token, signOut])

  const redeem = useCallback(
    async (text: string) => {
      const now = Date.now()
      // The camera sees the same code many times a second; ask the server once.
      if (text === lastRead.current.text && now - lastRead.current.at < SAME_CODE_PAUSE_MS) return
      lastRead.current = { text, at: now }
      try {
        setAnswer(
          await call<ScanAnswer>('POST', '/scan/redeem', token, {
            occurrence: showingId,
            token: text,
          }),
        )
      } catch (caught) {
        if (caught instanceof SignedOut) signOut()
        else setError('Could not check that ticket. Try again.')
      }
    },
    [token, showingId, signOut],
  )

  // Camera loop: the browser's own detector when it has one, otherwise a small JavaScript reader.
  useEffect(() => {
    if (!token || !showingId || !navigator.mediaDevices?.getUserMedia) return
    let stream: MediaStream | undefined
    let timer: ReturnType<typeof setInterval> | undefined
    let stopped = false
    const canvas = document.createElement('canvas')
    navigator.mediaDevices
      .getUserMedia({ video: { facingMode: 'environment' }, audio: false })
      .then((media) => {
        if (stopped) {
          media.getTracks().forEach((t) => t.stop())
          return
        }
        stream = media
        const video = videoRef.current
        if (!video) return
        video.srcObject = media
        void video.play()
        const Detector = (
          window as unknown as {
            BarcodeDetector?: new (o: object) => {
              detect: (v: HTMLVideoElement) => Promise<{ rawValue: string }[]>
            }
          }
        ).BarcodeDetector
        const detector = Detector ? new Detector({ formats: ['qr_code'] }) : null
        let busy = false
        timer = setInterval(async () => {
          if (busy || video.videoWidth === 0) return
          busy = true
          try {
            if (detector) {
              const found = await detector.detect(video)
              if (found[0]) void redeem(found[0].rawValue)
            } else {
              // A small frame keeps old phones quick.
              const scale = Math.min(1, 480 / video.videoWidth)
              canvas.width = video.videoWidth * scale
              canvas.height = video.videoHeight * scale
              const context = canvas.getContext('2d', { willReadFrequently: true })
              context?.drawImage(video, 0, 0, canvas.width, canvas.height)
              const image = context?.getImageData(0, 0, canvas.width, canvas.height)
              const read = image && jsQR(image.data, image.width, image.height)
              if (read) void redeem(read.data)
            }
          } finally {
            busy = false
          }
        }, SCAN_EVERY_MS)
      })
      .catch(() => setError('The camera is not available. Type the code instead.'))
    return () => {
      stopped = true
      if (timer) clearInterval(timer)
      stream?.getTracks().forEach((t) => t.stop())
    }
  }, [token, showingId, redeem])

  if (!token)
    return (
      <main className="scanner">
        <h1>Pair this scanner</h1>
        <form onSubmit={pair}>
          <label>
            Pairing code
            <input
              value={code}
              autoCapitalize="characters"
              onChange={(e) => setCode(e.target.value)}
            />
          </label>
          <button type="submit" disabled={!code.trim()}>
            Pair
          </button>
        </form>
        {error && <p role="alert">{error}</p>}
      </main>
    )

  return (
    <main className="scanner">
      <h1>Scanner</h1>
      <label>
        Checking
        <select value={showingId} onChange={(e) => setShowingId(e.target.value)}>
          {showings.map((s) => (
            <option key={s.id} value={s.id}>
              {s.event} · {formatDateTime(s.starts_at, zone)} · {s.room}
            </option>
          ))}
        </select>
      </label>
      {showings.length === 0 && <p>No showings today.</p>}
      <video ref={videoRef} playsInline muted aria-label="Camera" />
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (typed && showingId) void redeem(typed.trim())
          setTyped('')
        }}
      >
        <label>
          Type a code
          <input value={typed} onChange={(e) => setTyped(e.target.value)} />
        </label>
        <button type="submit" disabled={!typed || !showingId}>
          Check
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {answer && (
        <section
          className={answer.result === 'accepted' ? 'scan-ok' : 'scan-no'}
          role="status"
          aria-label={answer.result === 'accepted' ? 'Accepted' : 'Refused'}
        >
          {answer.result === 'accepted' ? (
            <h2>Let in: seat {answer.seat_key}</h2>
          ) : (
            <>
              <h2>Not allowed</h2>
              <p>{refusal(answer, zone)}</p>
              {answer.seat_key && <p>Seat {answer.seat_key}</p>}
            </>
          )}
          <button type="button" onClick={() => setAnswer(null)}>
            Next
          </button>
        </section>
      )}
    </main>
  )
}
