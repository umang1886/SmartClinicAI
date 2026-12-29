import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ApiError, apiRequest, authenticatedApiRequest } from '../lib/api'
import { clearAuthSession, readAuthSession } from './session'

export type UserRole = 'patient' | 'receptionist' | 'doctor' | 'lab_staff' | 'pharmacist'
export type AuthProfile = {
  id: string
  role: UserRole
  full_name: string
  email: string | null
  patient_id: string | null
  patient_code: string | null
}
type AuthStatus = 'loading' | 'anonymous' | 'unregistered' | 'authenticated' | 'unavailable'
type AuthContextValue = {
  profile: AuthProfile | null
  status: AuthStatus
  error: string | null
  refreshProfile: () => Promise<AuthProfile | null>
  signOut: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

function messageFromError(error: unknown) {
  return error instanceof Error ? error.message : 'Could not load your account. Try again.'
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [profile, setProfile] = useState<AuthProfile | null>(null)
  const [status, setStatus] = useState<AuthStatus>('loading')
  const [error, setError] = useState<string | null>(null)
  const profileRef = useRef<AuthProfile | null>(null)

  const refreshProfile = useCallback(async () => {
    if (!readAuthSession()) {
      profileRef.current = null
      setProfile(null)
      setError(null)
      setStatus('anonymous')
      return null
    }
    if (!profileRef.current) setStatus('loading')
    try {
      const currentProfile = await authenticatedApiRequest<AuthProfile>('/auth/me')
      profileRef.current = currentProfile
      setProfile(currentProfile)
      setError(null)
      setStatus('authenticated')
      return currentProfile
    } catch (requestError) {
      if (requestError instanceof ApiError && requestError.status === 403) {
        profileRef.current = null
        setProfile(null)
        setError(requestError.message)
        setStatus('unregistered')
      } else if (requestError instanceof ApiError && requestError.status === 401) {
        clearAuthSession()
        profileRef.current = null
        setProfile(null)
        setError('Your sign-in session has expired. Please sign in again.')
        setStatus('anonymous')
      } else {
        setError(messageFromError(requestError))
        setStatus(profileRef.current ? 'authenticated' : 'unavailable')
      }
      return profileRef.current
    }
  }, [])

  useEffect(() => {
    void refreshProfile()
  }, [refreshProfile])

  const signOut = useCallback(async () => {
    const session = readAuthSession()
    try {
      if (session) {
        await apiRequest<void>('/auth/logout', {
          method: 'POST',
          body: { refresh_token: session.refresh_token },
        })
      }
    } finally {
      clearAuthSession()
      profileRef.current = null
      setProfile(null)
      setError(null)
      setStatus('anonymous')
    }
  }, [])

  const value = useMemo(
    () => ({ profile, status, error, refreshProfile, signOut }),
    [profile, status, error, refreshProfile, signOut],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth() {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside AuthProvider.')
  return context
}
