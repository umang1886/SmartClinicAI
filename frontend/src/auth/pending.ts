export type RegistrationDraft = {
  full_name: string
  email: string
  dob: string
  gender: string
  consent_ai: boolean
  consent_calls: boolean
  consent_whatsapp: boolean
  phone: string
}

const registrationKey = 'smartclinic.registration'
const resetPhoneKey = 'smartclinic.password-reset.phone'
let pendingRegistrationPassword: string | null = null

export function setPendingRegistrationPassword(password: string) {
  pendingRegistrationPassword = password
}

export function readPendingRegistrationPassword() {
  return pendingRegistrationPassword
}

export function clearPendingRegistrationPassword() {
  pendingRegistrationPassword = null
}

export function saveRegistrationDraft(draft: RegistrationDraft) {
  sessionStorage.setItem(registrationKey, JSON.stringify(draft))
}

export function readRegistrationDraft(): RegistrationDraft | null {
  const saved = sessionStorage.getItem(registrationKey)
  if (!saved) return null
  try {
    const parsed: unknown = JSON.parse(saved)
    if (
      typeof parsed === 'object'
      && parsed !== null
      && 'phone' in parsed
      && 'full_name' in parsed
      && typeof parsed.phone === 'string'
      && typeof parsed.full_name === 'string'
    ) {
      return parsed as RegistrationDraft
    }
  } catch {
    sessionStorage.removeItem(registrationKey)
  }
  return null
}

export function clearRegistrationDraft() {
  sessionStorage.removeItem(registrationKey)
}

export function saveResetPhone(phone: string) {
  sessionStorage.setItem(resetPhoneKey, phone)
}

export function readResetPhone() {
  return sessionStorage.getItem(resetPhoneKey)
}

export function clearResetPhone() {
  sessionStorage.removeItem(resetPhoneKey)
}
