import { useState, type FormEvent, type ReactNode } from 'react'
import { Activity, ArrowLeft, ArrowRight, ShieldCheck } from 'lucide-react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import type { UserRole } from './AuthContext'
import { useAuth } from './AuthContext'
import {
  clearPendingRegistrationPassword,
  clearRegistrationDraft,
  clearResetPhone,
  readPendingRegistrationPassword,
  readRegistrationDraft,
  readResetPhone,
  saveRegistrationDraft,
  saveResetPhone,
  setPendingRegistrationPassword,
  type RegistrationDraft,
} from './pending'
import { apiRequest } from '../lib/api'
import { saveAuthSession, type AuthSession } from './session'
import { Button } from '../components/ui/Button'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'

const staffRoles: Array<{ label: string; value: Exclude<UserRole, 'patient'> }> = [
  { label: 'Receptionist', value: 'receptionist' },
  { label: 'Doctor', value: 'doctor' },
  { label: 'Laboratory staff', value: 'lab_staff' },
  { label: 'Pharmacist', value: 'pharmacist' },
]

function AuthFrame({ children, eyebrow, title }: { children: ReactNode; eyebrow: string; title: string }) {
  return (
    <main className="auth-page">
      <header className="auth-brand">
        <Link aria-label="SmartClinic home" className="brand auth-brand__link" to="/">
          <span className="brand__mark"><Activity aria-hidden="true" size={18} /></span>
          <span className="brand__name">smartclinic<span>AI</span></span>
        </Link>
        <Link className="auth-home-link" to="/">Clinic home</Link>
      </header>
      <section aria-labelledby="auth-title" className="auth-card">
        <p className="eyebrow">{eyebrow}</p>
        <h1 id="auth-title">{title}</h1>
        {children}
      </section>
      <p className="auth-footnote"><ShieldCheck aria-hidden="true" size={14} /> Your health information is private to your account.</p>
    </main>
  )
}

function FormError({ children }: { children: ReactNode }) {
  return <p className="auth-alert auth-alert--error" role="alert">{children}</p>
}

function logAuthFailure(operation: string, error: unknown) {
  const details = error && typeof error === 'object'
    ? error as { code?: unknown; status?: unknown }
    : null
  console.error('[auth] Backend authentication request failed', {
    operation,
    code: typeof details?.code === 'string' ? details.code : undefined,
    status: typeof details?.status === 'number' ? details.status : undefined,
    errorName: error instanceof Error ? error.name : 'UnknownError',
  })
}

function FormSuccess({ children }: { children: ReactNode }) {
  return <p className="auth-alert auth-alert--success" role="status">{children}</p>
}

function normalizeE164Phone(value: string) {
  const phone = value.trim().replace(/[\s()-]/g, '')
  return /^\+[1-9]\d{7,14}$/.test(phone) ? phone : null
}

export function HomePage() {
  return (
    <main className="public-home">
      <header className="public-home__header">
        <Link className="brand" to="/">
          <span className="brand__mark"><Activity aria-hidden="true" size={18} /></span>
          <span className="brand__name">smartclinic<span>AI</span></span>
        </Link>
        <nav aria-label="Account navigation" className="public-home__nav">
          <Link to="/staff/login">Staff login</Link>
          <Link to="/login">Patient login</Link>
          <Link className="button button--primary button--small" to="/register">Create patient account</Link>
        </nav>
      </header>
      <section className="public-home__hero">
        <p className="eyebrow">ONE ID. ONE PLATFORM. COMPLETE HEALTHCARE.</p>
        <h1>Care, connected from your first visit.</h1>
        <p>Book appointments and access your clinic records securely in one place.</p>
        <div className="public-home__actions">
          <Link className="button button--primary button--medium" to="/register">Create patient account <ArrowRight size={16} /></Link>
          <Link className="button button--secondary button--medium" to="/login">Patient sign in</Link>
        </div>
      </section>
      <section aria-label="SmartClinic panels" className="public-home__panels">
        <div><span>01</span><strong>Patient portal</strong><p>Appointments and personal clinic records.</p></div>
        <div><span>02</span><strong>Reception</strong><p>Scheduling, check-in, and billing workflows.</p></div>
        <div><span>03</span><strong>Doctor</strong><p>Consultation and patient care workspace.</p></div>
        <div><span>04</span><strong>Laboratory</strong><p>Verified tests and report handling.</p></div>
        <div><span>05</span><strong>Pharmacy</strong><p>Verified prescriptions and inventory.</p></div>
      </section>
      <footer className="public-home__footer">
        <span>SmartClinic AI · Patient information is available only to authorised accounts.</span>
        <Link to="/preview">View sample dashboard</Link>
      </footer>
    </main>
  )
}

export function PatientLoginPage() {
  const navigate = useNavigate()
  const { refreshProfile } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setBusy(true)
    const form = new FormData(event.currentTarget)
    const phone = normalizeE164Phone(String(form.get('phone') ?? ''))
    const password = String(form.get('password') ?? '')
    if (!phone) {
      setError('Enter your mobile number with country code, for example +919876543210.')
      setBusy(false)
      return
    }
    try {
      const session = await apiRequest<AuthSession>('/auth/patient/login', {
        method: 'POST',
        body: { phone, password },
      })
      saveAuthSession(session)
      const profile = await refreshProfile()
      if (!profile) {
        setError('Sign-in succeeded, but your clinic profile could not be loaded. Please try again.')
        return
      }
      if (profile.role !== 'patient') throw new Error('The sign-in details could not be verified.')
      navigate('/patient', { replace: true })
    } catch (submitError) {
      logAuthFailure('patient_password_login', submitError)
      setError(submitError instanceof Error ? submitError.message : 'Sign in could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="PATIENT PORTAL" title="Sign in to your account">
      <p className="auth-description">Use the verified mobile number on your patient account.</p>
      <form className="auth-form" onSubmit={submit}>
        <Input autoComplete="tel" label="Mobile number" name="phone" placeholder="+91 98765 43210" required />
        <Input autoComplete="current-password" label="Password" name="password" type="password" required />
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? 'Signing in…' : 'Sign in'}</Button>
      </form>
      <div className="auth-links">
        <Link to="/forgot-password">Forgot password?</Link>
        <span>New to SmartClinic? <Link to="/register">Create an account</Link></span>
      </div>
      <p className="auth-separator"><span>Staff member?</span> <Link to="/staff/login">Go to staff login</Link></p>
    </AuthFrame>
  )
}

export function RegisterPage() {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    const form = new FormData(event.currentTarget)
    const phone = normalizeE164Phone(String(form.get('phone') ?? ''))
    if (!phone) {
      setError('Enter your mobile number with country code, for example +919876543210.')
      setBusy(false)
      return
    }

    const draft: RegistrationDraft = {
      full_name: String(form.get('full_name') ?? '').trim(),
      phone,
      email: String(form.get('email') ?? '').trim(),
      dob: String(form.get('dob') ?? ''),
      gender: String(form.get('gender') ?? ''),
      consent_ai: form.get('consent_ai') === 'on',
      consent_calls: form.get('consent_calls') === 'on',
      consent_whatsapp: form.get('consent_whatsapp') === 'on',
    }
    const password = String(form.get('password') ?? '')
    const confirmPassword = String(form.get('confirm_password') ?? '')
    if (password !== confirmPassword) {
      setError('The passwords do not match.')
      setBusy(false)
      return
    }

    try {
      await apiRequest('/auth/patient/register/start', {
        method: 'POST',
        body: { phone: draft.phone },
      })
      saveRegistrationDraft(draft)
      setPendingRegistrationPassword(password)
      navigate('/verify-otp')
    } catch (submitError) {
      logAuthFailure('phone_signup', submitError)
      setError(submitError instanceof Error ? submitError.message : 'Registration could not be started.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="PATIENT REGISTRATION" title="Create your account">
      <p className="auth-description">Verify your mobile number to activate your patient account. No staff roles are available here.</p>
      <form className="auth-form" onSubmit={submit}>
        <Input autoComplete="name" label="Full name" maxLength={160} name="full_name" required />
        <Input autoComplete="tel" label="Mobile number" name="phone" placeholder="+91 98765 43210" required />
        <Input autoComplete="email" label="Email" name="email" type="email" required />
        <Input label="Date of birth" name="dob" type="date" required />
        <Input autoComplete="new-password" label="Create password" minLength={8} name="password" type="password" required />
        <Input autoComplete="new-password" label="Confirm password" minLength={8} name="confirm_password" type="password" required />
        <Select
          label="Gender"
          name="gender"
          options={[
            { label: 'Female', value: 'female' },
            { label: 'Male', value: 'male' },
            { label: 'Non-binary', value: 'non_binary' },
            { label: 'Prefer not to say', value: 'prefer_not_to_say' },
            { label: 'Unspecified', value: 'unspecified' },
          ]}
          placeholder="Choose an option"
          required
        />
        <fieldset className="consent-fields">
          <legend>Optional communication and processing consent</legend>
          <label><input name="consent_calls" type="checkbox" /> I agree to receive appointment calls.</label>
          <label><input name="consent_whatsapp" type="checkbox" /> I agree to receive clinic updates on WhatsApp.</label>
          <label><input name="consent_ai" type="checkbox" /> I agree to AI processing for lab report explanations.</label>
        </fieldset>
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? 'Sending verification…' : 'Continue to mobile verification'}</Button>
      </form>
      <p className="auth-separator">Already registered? <Link to="/login">Sign in</Link></p>
    </AuthFrame>
  )
}

export function RegistrationOtpPage() {
  const draft = readRegistrationDraft()
  const password = readPendingRegistrationPassword()
  if (!draft || !password) return <Navigate replace to="/register" />
  return <RegistrationOtpForm draft={draft} password={password} />
}

function RegistrationOtpForm({ draft, password }: { draft: RegistrationDraft; password: string }) {
  const navigate = useNavigate()
  const { refreshProfile } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [patientCode, setPatientCode] = useState('')

  async function resendCode() {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await apiRequest('/auth/patient/register/start', {
        method: 'POST',
        body: { phone: draft.phone },
      })
      setNotice('A new verification code was requested. Use the newest code you receive.')
    } catch (resendError) {
      logAuthFailure('signup_otp_resend', resendError)
      setError(resendError instanceof Error ? resendError.message : 'A new verification code could not be requested.')
    } finally {
      setBusy(false)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const form = new FormData(event.currentTarget)
      const session = await apiRequest<AuthSession>('/auth/patient/register/verify', {
        method: 'POST',
        body: {
          phone: draft.phone,
          code: String(form.get('token') ?? '').trim(),
          password,
          full_name: draft.full_name,
          email: draft.email,
          dob: draft.dob,
          gender: draft.gender,
          consent_ai: draft.consent_ai,
          consent_calls: draft.consent_calls,
          consent_whatsapp: draft.consent_whatsapp,
        },
      })
      saveAuthSession(session)
      setPatientCode(session.profile.patient_code ?? '')
      clearRegistrationDraft()
      clearPendingRegistrationPassword()
      const profile = await refreshProfile()
      if (profile?.role === 'patient') {
        navigate('/patient', { replace: true })
      } else {
        setError(`Your account was created with Patient ID ${session.profile.patient_code ?? ''}, but the portal could not load. Please sign in again.`)
      }
    } catch (submitError) {
      logAuthFailure('patient_registration_verify', submitError)
      setError(submitError instanceof Error ? submitError.message : 'Mobile verification could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="MOBILE VERIFICATION" title="Check your phone">
      <p className="auth-description">Enter the code sent to {draft.phone} to verify your mobile number and create your patient account.</p>
      {patientCode ? <FormSuccess>Your Patient ID is {patientCode}.</FormSuccess> : null}
      <form className="auth-form" onSubmit={submit}>
        <Input autoComplete="one-time-code" inputMode="numeric" label="Verification code" maxLength={10} minLength={4} name="token" pattern="[0-9]{4,10}" required />
        {notice ? <FormSuccess>{notice}</FormSuccess> : null}
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? 'Verifying…' : 'Verify and create account'}</Button>
      </form>
      <Button disabled={busy} onClick={() => void resendCode()} type="button" variant="secondary">
        {busy ? 'Requesting…' : 'Resend code'}
      </Button>
      <button
        className="auth-back"
        onClick={() => {
          clearPendingRegistrationPassword()
          clearRegistrationDraft()
          navigate('/register')
        }}
        type="button"
      >
        <ArrowLeft size={15} /> Edit registration details
      </button>
    </AuthFrame>
  )
}

export function StaffLoginPage() {
  const navigate = useNavigate()
  const { refreshProfile, signOut } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [requested, setRequested] = useState(false)
  const [phone, setPhone] = useState('')
  const [role, setRole] = useState('')

  async function resendCode() {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await apiRequest('/auth/staff/otp/start', {
        method: 'POST',
        body: { role, phone },
      })
      setNotice(`If an active ${role.replace('_', ' ')} account has this number, a code has been sent.`)
    } catch (requestError) {
      logAuthFailure('staff_otp_resend', requestError)
      setError(requestError instanceof Error ? requestError.message : 'A new code could not be requested.')
    } finally {
      setBusy(false)
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      if (!requested) {
        const form = new FormData(event.currentTarget)
        const normalizedPhone = normalizeE164Phone(String(form.get('phone') ?? ''))
        const selectedRole = String(form.get('role') ?? '')
        if (!normalizedPhone) throw new Error('Enter your mobile number with country code.')
        await apiRequest('/auth/staff/otp/start', {
          method: 'POST',
          body: { role: selectedRole, phone: normalizedPhone },
        })
        setPhone(normalizedPhone)
        setRole(selectedRole)
        setRequested(true)
        setNotice(`If an active ${selectedRole.replace('_', ' ')} account has this number, a code has been sent.`)
      } else {
        const form = new FormData(event.currentTarget)
        const session = await apiRequest<AuthSession>('/auth/staff/otp/verify', {
          method: 'POST',
          body: {
            phone,
            role,
            code: String(form.get('token') ?? '').trim(),
          },
        })
        saveAuthSession(session)
        const profile = await refreshProfile()
        if (!profile || profile.role !== role) {
          await signOut()
          throw new Error('The sign-in details could not be verified.')
        }
        navigate(roleHome(profile.role), { replace: true })
      }
    } catch (submitError) {
      logAuthFailure(requested ? 'staff_otp_verify' : 'staff_otp_start', submitError)
      setError(submitError instanceof Error ? submitError.message : 'Incorrect email, password or role.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="STAFF ACCESS" title="Sign in to your workspace">
      <p className="auth-description">Staff accounts are created by the clinic administrator. Public staff registration is not available.</p>
      <form className="auth-form" onSubmit={submit}>
        {!requested ? (
          <>
            <Select
              label="Work role"
              name="role"
              onChange={(event) => setRole(event.target.value)}
              options={staffRoles}
              placeholder="Select your role"
              required
            />
            <Input autoComplete="tel" label="Registered mobile number" name="phone" placeholder="+91 98765 43210" required />
          </>
        ) : (
          <>
            <p className="auth-description">Enter the verification code sent to {phone}.</p>
            <Input autoComplete="one-time-code" inputMode="numeric" label="Verification code" maxLength={10} minLength={4} name="token" pattern="[0-9]{4,10}" required />
          </>
        )}
        {notice ? <FormSuccess>{notice}</FormSuccess> : null}
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? requested ? 'Verifying…' : 'Sending code…' : requested ? 'Verify and sign in' : 'Send verification code'}</Button>
      </form>
      {requested ? (
        <div className="auth-links">
          <button className="auth-back" disabled={busy} onClick={() => void resendCode()} type="button">Resend code</button>
          <button className="auth-back" disabled={busy} onClick={() => { setRequested(false); setError(''); setNotice('') }} type="button">Change mobile number</button>
        </div>
      ) : null}
      <p className="auth-separator">Patient? <Link to="/login">Use patient sign in</Link></p>
    </AuthFrame>
  )
}

export function ForgotPasswordPage() {
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    const phone = normalizeE164Phone(String(new FormData(event.currentTarget).get('phone') ?? ''))
    if (!phone) {
      setError('Enter your mobile number with country code.')
      setBusy(false)
      return
    }
    try {
      await apiRequest('/auth/password-reset/start', {
        method: 'POST',
        body: { phone },
      })
      saveResetPhone(phone)
      setSent(true)
      navigate('/reset-password')
    } catch (submitError) {
      logAuthFailure('patient_password_reset_start', submitError)
      setError(submitError instanceof Error ? submitError.message : 'A reset code could not be requested.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="ACCOUNT RECOVERY" title="Reset your password">
      <p className="auth-description">We’ll send a one-time code to the mobile number on your patient account.</p>
      {sent ? <FormSuccess>If an account exists for that mobile number, a code has been sent.</FormSuccess> : null}
      <form className="auth-form" onSubmit={submit}>
        <Input autoComplete="tel" label="Mobile number" name="phone" placeholder="+91 98765 43210" required />
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? 'Requesting code…' : 'Send reset code'}</Button>
      </form>
      <Link className="auth-back" to="/login"><ArrowLeft size={15} /> Back to sign in</Link>
    </AuthFrame>
  )
}

export function ResetPasswordPage() {
  const phone = readResetPhone()
  if (!phone) return <Navigate replace to="/forgot-password" />
  return <ResetPasswordForm phone={phone} />
}

function ResetPasswordForm({ phone }: { phone: string }) {
  const navigate = useNavigate()
  const { refreshProfile } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    const form = new FormData(event.currentTarget)
    const token = String(form.get('token') ?? '').trim()
    const password = String(form.get('password') ?? '')
    const confirmPassword = String(form.get('confirm_password') ?? '')
    if (password !== confirmPassword) {
      setError('The passwords do not match.')
      setBusy(false)
      return
    }

    try {
      const session = await apiRequest<AuthSession>('/auth/password-reset/verify', {
        method: 'POST',
        body: { phone, code: token, password },
      })
      saveAuthSession(session)
      clearResetPhone()
      const profile = await refreshProfile()
      if (profile?.role !== 'patient') {
        throw new Error('Password reset could not be completed for this patient account.')
      }
      navigate('/patient', { replace: true })
    } catch (submitError) {
      logAuthFailure('patient_password_reset', submitError)
      setError(submitError instanceof Error ? submitError.message : 'Password reset could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="ACCOUNT RECOVERY" title="Choose a new password">
      <p className="auth-description">Enter the reset code sent to {phone}, then choose a new password.</p>
      <form className="auth-form" onSubmit={submit}>
        <Input autoComplete="one-time-code" inputMode="numeric" label="Reset code" maxLength={6} minLength={6} name="token" pattern="[0-9]{6}" required />
        <Input autoComplete="new-password" label="New password" minLength={8} name="password" type="password" required />
        <Input autoComplete="new-password" label="Confirm new password" minLength={8} name="confirm_password" type="password" required />
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy} type="submit">{busy ? 'Updating password…' : 'Verify code and update password'}</Button>
      </form>
      <button className="auth-back" onClick={() => navigate('/forgot-password')} type="button"><ArrowLeft size={15} /> Request another code</button>
    </AuthFrame>
  )
}

export function roleHome(role: UserRole) {
  if (role === 'patient') return '/patient'
  if (role === 'receptionist') return '/reception'
  if (role === 'doctor') return '/doctor'
  if (role === 'lab_staff') return '/lab'
  return '/pharmacy'
}

export function UnavailableAuthNotice() {
  const { error, refreshProfile } = useAuth()
  return (
    <section className="auth-card auth-card--notice">
      <p className="eyebrow">ACCOUNT STATUS</p>
      <h1>We couldn’t verify your account</h1>
      <FormError>{error ?? 'Please check your connection and try again.'}</FormError>
      <Button onClick={() => void refreshProfile()} variant="secondary">Try again</Button>
      <Link className="auth-back" to="/login">Return to patient sign in</Link>
    </section>
  )
}
