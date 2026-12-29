import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Session } from '@supabase/supabase-js'
import { ApiError, apiRequest } from '../lib/api'
import { isSupabaseConfigured, supabase } from '../lib/supabase'

export type UserRole = 'patient' | 'receptionist' | 'doctor' | 'lab_staff' | 'pharmacist'
export type AuthProfile = {
  id: string
  role: UserRole
  full_name: string
  email: string | null
  patient_id: string | null
  patient_code: string | null
}
type AuthStatus = 'loading' | 'anonymous' | 'unregistered' | 'authenticated' | 'unavailable' | 'unconfigured'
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
  const [status, setStatus] = useState<AuthStatus>(isSupabaseConfigured ? 'loading' : 'unconfigured')
  const [error, setError] = useState<string | null>(null)
  const profileRef = useRef<AuthProfile | null>(null)

  const syncSession = useCallback(async (session: Session | null): Promise<AuthProfile | null> => {
    if (!session) {
      profileRef.current = null
      setProfile(null)
      setError(null)
      setStatus('anonymous')
      return null
    }

    if (!profileRef.current) setStatus('loading')
    try {
      const currentProfile = await apiRequest<AuthProfile>('/auth/me', { accessToken: session.access_token })
      profileRef.current = currentProfile
      setProfile(currentProfile)
      setError(null)
      setStatus('authenticated')
      return currentProfile
    } catch (requestError) {
      if (!(requestError instanceof ApiError && [401, 403].includes(requestError.status)) && profileRef.current) {
        setError(messageFromError(requestError))
        setStatus('authenticated')
        return profileRef.current
      }
      profileRef.current = null
      setProfile(null)
      if (requestError instanceof ApiError && requestError.status === 403) {
        setError(requestError.message)
        setStatus('unregistered')
      } else if (requestError instanceof ApiError && requestError.status === 401) {
        setError('Your sign-in session has expired. Please sign in again.')
        setStatus('anonymous')
      } else {
        setError(messageFromError(requestError))
        setStatus('unavailable')
      }
      return null
    }
  }, [])

  const refreshProfile = useCallback(async () => {
    if (!supabase) {
      setStatus('unconfigured')
      return null
    }
    const { data, error: sessionError } = await supabase.auth.getSession()
    if (sessionError) {
      setError(sessionError.message)
      setStatus('unavailable')
      return null
    }
    return syncSession(data.session)
  }, [syncSession])

  useEffect(() => {
    if (!supabase) {
      setStatus('unconfigured')
      return
    }

    let active = true
    void supabase.auth.getSession().then(({ data, error: sessionError }) => {
      if (!active) return
      if (sessionError) {
        setError(sessionError.message)
        setStatus('unavailable')
        return
      }
      void syncSession(data.session)
    })

    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, session) => {
      queueMicrotask(() => {
        if (!active) return
        if (event === 'TOKEN_REFRESHED' && session && profileRef.current) return
        void syncSession(session)
      })
    })

    return () => {
      active = false
      subscription.unsubscribe()
    }
  }, [syncSession])

  const signOut = useCallback(async () => {
    if (!supabase) return
    const { error: signOutError } = await supabase.auth.signOut()
    if (signOutError) throw signOutError
    profileRef.current = null
    setProfile(null)
    setError(null)
    setStatus('anonymous')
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
