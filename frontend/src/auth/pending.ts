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
const registrationVerifiedKey = 'smartclinic.registration.verified'
const resetPhoneKey = 'smartclinic.password-reset.phone'

export function saveRegistrationDraft(draft: RegistrationDraft) {
  sessionStorage.setItem(registrationKey, JSON.stringify(draft))
  sessionStorage.removeItem(registrationVerifiedKey)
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

export function markRegistrationVerified() {
  sessionStorage.setItem(registrationVerifiedKey, 'true')
}

export function clearRegistrationVerified() {
  sessionStorage.removeItem(registrationVerifiedKey)
}

export function isRegistrationVerified() {
  return sessionStorage.getItem(registrationVerifiedKey) === 'true'
}

export function clearRegistrationDraft() {
  sessionStorage.removeItem(registrationKey)
  sessionStorage.removeItem(registrationVerifiedKey)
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
