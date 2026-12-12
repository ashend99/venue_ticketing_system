import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import { api, ApiError } from './api'
import type { Mode, User } from './types'

interface AuthState {
  /** undefined while we are still asking the server who is signed in. */
  user: User | null | undefined
  setUser: (user: User | null) => void
  signOut: () => Promise<void>
  /** The signed-in user's mode for an action. Anything unknown counts as not allowed. */
  modeFor: (action: string) => Mode
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null | undefined>(undefined)

  useEffect(() => {
    api<User>('GET', '/auth/me')
      .then(setUser)
      .catch((error) => {
        // 401 / 403 simply mean nobody is signed in; anything else is also treated as signed out.
        if (!(error instanceof ApiError)) console.error(error)
        setUser(null)
      })
  }, [])

  const signOut = useCallback(async () => {
    await api('POST', '/auth/logout')
    setUser(null)
  }, [])

  const value = useMemo<AuthState>(
    () => ({
      user,
      setUser,
      signOut,
      modeFor: (action) => user?.permissions[action] ?? 'not_allowed',
    }),
    [user, signOut],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside AuthProvider')
  return value
}
