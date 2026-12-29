import type { AuthProfile } from './AuthContext'

export type AuthSession = {
  access_token: string
  refresh_token: string
  expires_in: number
  token_type: 'bearer'
  profile: AuthProfile
}

const sessionKey = 'smartclinic.backend.session'

export function readAuthSession(): AuthSession | null {
  const saved = sessionStorage.getItem(sessionKey)
  if (!saved) return null
  try {
    const parsed: unknown = JSON.parse(saved)
    if (
      typeof parsed === 'object'
      && parsed !== null
      && 'access_token' in parsed
      && 'refresh_token' in parsed
      && typeof parsed.access_token === 'string'
      && typeof parsed.refresh_token === 'string'
    ) {
      return parsed as AuthSession
    }
  } catch {
    sessionStorage.removeItem(sessionKey)
  }
  return null
}

export function saveAuthSession(session: AuthSession) {
  sessionStorage.setItem(sessionKey, JSON.stringify(session))
}

export function clearAuthSession() {
  sessionStorage.removeItem(sessionKey)
}
