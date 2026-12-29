import { clearAuthSession, readAuthSession, saveAuthSession, type AuthSession } from '../auth/session'

const API_URL = (import.meta.env.VITE_API_URL || 'http://localhost:8000/api/v1').replace(/\/+$/, '')

export type ApiRequestOptions = {
  accessToken?: string
  body?: unknown
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH'
}

export type ApiErrorBody = {
  error?: {
    code?: string
    message?: string
  }
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(
    message: string,
    status: number,
    code: string,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

let refreshInFlight: Promise<AuthSession> | null = null

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const headers = new Headers({ Accept: 'application/json' })
  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData
  if (options.body !== undefined && !isFormData) headers.set('Content-Type', 'application/json')
  if (options.accessToken) headers.set('Authorization', `Bearer ${options.accessToken}`)

  const response = await fetch(`${API_URL}${path}`, {
    method: options.method ?? 'GET',
    headers,
    body: options.body === undefined
      ? undefined
      : isFormData
        ? options.body as FormData
        : JSON.stringify(options.body),
  })

  if (response.status === 204) return undefined as T

  let payload: T | ApiErrorBody
  try {
    payload = await response.json() as T | ApiErrorBody
  } catch {
    throw new Error('The clinic server returned an unreadable response.')
  }

  if (!response.ok) {
    const error = (payload as ApiErrorBody).error
    throw new ApiError(
      error?.message ?? 'The request could not be completed.',
      response.status,
      error?.code ?? 'REQUEST_FAILED',
    )
  }
  return payload as T
}

export async function authenticatedApiRequest<T>(
  path: string,
  options: Omit<ApiRequestOptions, 'accessToken'> = {},
): Promise<T> {
  let session = readAuthSession()
  if (!session) throw new Error('Your sign-in session has expired. Please sign in again.')
  try {
    return await apiRequest<T>(path, { ...options, accessToken: session.access_token })
  } catch (requestError) {
    if (!(requestError instanceof ApiError) || requestError.status !== 401 || path === '/auth/refresh') {
      throw requestError
    }
    try {
      const currentSession = readAuthSession()
      if (currentSession && currentSession.access_token !== session.access_token) {
        session = currentSession
      } else {
        refreshInFlight ??= apiRequest<AuthSession>('/auth/refresh', {
          method: 'POST',
          body: { refresh_token: session.refresh_token },
        }).finally(() => {
          refreshInFlight = null
        })
        session = await refreshInFlight
      }
      saveAuthSession(session)
      return await apiRequest<T>(path, { ...options, accessToken: session.access_token })
    } catch (refreshError) {
      clearAuthSession()
      throw refreshError
    }
  }
}
