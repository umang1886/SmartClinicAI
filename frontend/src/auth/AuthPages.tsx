import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Activity, ArrowLeft, ArrowRight, CalendarDays, FileText, ShieldCheck } from 'lucide-react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import type { UserRole } from './AuthContext'
import { useAuth } from './AuthContext'
import {
  clearRegistrationDraft,
  clearRegistrationVerified,
  clearResetPhone,
  isRegistrationVerified,
  readRegistrationDraft,
  readResetPhone,
  saveRegistrationDraft,
  saveResetPhone,
  markRegistrationVerified,
  type RegistrationDraft,
} from './pending'
import { ApiError, apiRequest } from '../lib/api'
import { getSupabaseClient, isSupabaseConfigured } from '../lib/supabase'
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
        {!isSupabaseConfigured ? (
          <div className="auth-alert auth-alert--error" role="alert">
            Authentication is not configured. Set <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code> in <code>frontend/.env.local</code>, then restart Vite.
          </div>
        ) : null}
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
  console.error('[auth] Supabase request failed', {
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

function normalizeSupabasePhone(value: string | null | undefined) {
  const phone = value?.trim().replace(/[\s()-]/g, '') ?? ''
  const normalized = phone.startsWith('+') ? phone : `+${phone}`
  return /^\+[1-9]\d{7,14}$/.test(normalized) ? normalized : null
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
        <div className="public-home__hero-copy">
          <p className="eyebrow">ONE ID. ONE PLATFORM. COMPLETE HEALTHCARE.</p>
          <h1>Care, connected from your first visit.</h1>
          <p>Book appointments and access your clinic records securely in one place.</p>
          <div className="public-home__actions">
            <Link className="button button--primary button--medium" to="/register">Create patient account <ArrowRight size={16} /></Link>
            <Link className="button button--secondary button--medium" to="/login">Patient sign in</Link>
          </div>
          <div className="public-home__privacy-note"><ShieldCheck aria-hidden="true" size={16} /><span>Your health information stays private to your account.</span></div>
        </div>
        <aside aria-label="Patient portal features" className="public-home__feature-card">
          <div className="public-home__feature-card-heading">
            <span className="public-home__feature-card-mark"><Activity aria-hidden="true" size={18} /></span>
            <div><p className="eyebrow">YOUR PATIENT PORTAL</p><strong>Every step, in one place</strong></div>
          </div>
          <div className="public-home__feature-list">
            <div className="public-home__feature-row">
              <span className="public-home__feature-icon"><CalendarDays aria-hidden="true" size={17} /></span>
              <span><strong>Appointments</strong><small>Book and manage clinic visits.</small></span>
            </div>
            <div className="public-home__feature-row">
              <span className="public-home__feature-icon"><FileText aria-hidden="true" size={17} /></span>
              <span><strong>Reports and records</strong><small>Find your clinic information when you need it.</small></span>
            </div>
            <div className="public-home__feature-row">
              <span className="public-home__feature-icon"><ShieldCheck aria-hidden="true" size={17} /></span>
              <span><strong>Private access</strong><small>Your health information is protected by your account.</small></span>
            </div>
          </div>
          <div className="public-home__feature-card-footer"><span aria-hidden="true" />Secure access for every visit</div>
        </aside>
      </section>
      <div className="public-home__section-heading">
        <div><p className="eyebrow">CONNECTED CLINIC WORKFLOW</p><h2>Support at every step of care</h2></div>
        <p>One clinic platform for patients and care teams.</p>
      </div>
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
  const { refreshProfile, signOut } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [canResumeRegistration, setCanResumeRegistration] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setCanResumeRegistration(false)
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
      const { error: signInError } = await getSupabaseClient().auth.signInWithPassword({ phone, password })
      if (signInError) throw new Error('Incorrect mobile number or password.')
      const profile = await refreshProfile()
      if (!profile) {
        setCanResumeRegistration(true)
        setError('Your mobile number and password were accepted, but the clinic could not verify your patient profile.')
        return
      }
      if (profile.role !== 'patient') {
        await signOut()
        throw new Error('Incorrect mobile number or password.')
      }
      navigate('/patient', { replace: true })
    } catch (submitError) {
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
        {canResumeRegistration ? <p className="auth-separator">Recently verified? <Link to="/verify-otp">Resume registration</Link></p> : null}
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Signing in…' : 'Sign in'}</Button>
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

    const draft = {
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
    try {
      const { data, error: signUpError } = await getSupabaseClient().auth.signUp({
        phone: draft.phone,
        password,
        options: { data: { full_name: draft.full_name } },
      })
      if (signUpError) throw signUpError
      if (!data.user) {
        throw new Error('Supabase did not return a signup user. Check the Supabase Auth logs and phone provider configuration.')
      }
      console.info('[auth] Supabase accepted phone signup', {
        userReturned: true,
        sessionIssued: Boolean(data.session),
      })
      saveRegistrationDraft(draft)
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
        <Input autoComplete="new-password" label="Password" minLength={8} name="password" type="password" required />
        <fieldset className="consent-fields">
          <legend>Optional communication and processing consent</legend>
          <label><input name="consent_calls" type="checkbox" /> I agree to receive appointment calls.</label>
          <label><input name="consent_whatsapp" type="checkbox" /> I agree to receive verification codes and clinic updates on WhatsApp.</label>
          <label><input name="consent_ai" type="checkbox" /> I agree to AI processing for lab report explanations.</label>
        </fieldset>
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Sending verification…' : 'Continue to mobile verification'}</Button>
      </form>
      <p className="auth-separator">Already registered? <Link to="/login">Sign in</Link></p>
    </AuthFrame>
  )
}

export function RegistrationOtpPage() {
  const draft = readRegistrationDraft()
  if (!draft) return <Navigate replace to="/register" />
  return <RegistrationOtpForm draft={draft} />
}

function RegistrationOtpForm({ draft }: { draft: RegistrationDraft }) {
  const navigate = useNavigate()
  const { refreshProfile } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [patientCode, setPatientCode] = useState('')
  const [verified, setVerified] = useState(false)

  useEffect(() => {
    if (!isSupabaseConfigured) return
    let active = true
    void getSupabaseClient().auth.getUser().then(({ data, error: userError }) => {
      if (!active) return
      if (userError) {
        clearRegistrationVerified()
        logAuthFailure('resume_phone_verification', userError)
        return
      }
      if (
        normalizeSupabasePhone(data.user?.phone) === draft.phone
        && data.user?.phone_confirmed_at
      ) {
        markRegistrationVerified()
        setVerified(true)
      } else if (isRegistrationVerified()) {
        clearRegistrationVerified()
      }
    }).catch((userError: unknown) => {
      if (!active) return
      clearRegistrationVerified()
      logAuthFailure('resume_phone_verification', userError)
    })
    return () => {
      active = false
    }
  }, [draft.phone])

  async function resendCode() {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const { error: resendError } = await getSupabaseClient().auth.resend({
        type: 'sms',
        phone: draft.phone,
      })
      if (resendError) throw resendError
      console.info('[auth] Supabase accepted signup OTP resend request')
      setNotice('Supabase accepted the resend request. Check your SMS messages; delivery is confirmed in Supabase Auth and Twilio logs.')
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
    let phase = 'verify_signup_otp'
    try {
      const auth = getSupabaseClient().auth
      if (!verified) {
        const form = new FormData(event.currentTarget)
        const token = String(form.get('token') ?? '').trim()
        const { data, error: verifyError } = await auth.verifyOtp({ phone: draft.phone, token, type: 'sms' })
        if (verifyError) {
          const [userResult, sessionResult] = await Promise.all([
            auth.getUser(),
            auth.getSession(),
          ])
          const currentUser = userResult.data.user
          const currentSession = sessionResult.data.session
          if (
            userResult.error
            || sessionResult.error
            || !currentUser?.phone_confirmed_at
            || normalizeSupabasePhone(currentUser.phone) !== draft.phone
            || !currentSession?.access_token
          ) {
            throw verifyError
          }
          markRegistrationVerified()
          setVerified(true)
        } else {
          if (!data.user || normalizeSupabasePhone(data.user.phone) !== draft.phone) {
            throw new Error('Supabase returned a verification session for a different phone number.')
          }
          if (!data.session?.access_token) {
            throw new Error('Supabase verified the code but did not return a sign-in session. Please sign in and resume registration.')
          }
          markRegistrationVerified()
          setVerified(true)
        }
      }
      phase = 'load_verified_session'
      const { data: sessionData, error: sessionError } = await auth.getSession()
      if (sessionError) throw sessionError
      if (
        !sessionData.session
        || normalizeSupabasePhone(sessionData.session.user.phone) !== draft.phone
      ) {
        clearRegistrationVerified()
        setVerified(false)
        throw new Error('Your Supabase session is missing or belongs to a different phone. Sign in again and resume registration.')
      }

      phase = 'complete_patient_registration'
      const result = await apiRequest<{ patient_code: string }>('/auth/complete-registration', {
        method: 'POST',
        accessToken: sessionData.session.access_token,
        body: {
          full_name: draft.full_name,
          email: draft.email,
          dob: draft.dob,
          gender: draft.gender,
          consent_ai: draft.consent_ai,
          consent_calls: draft.consent_calls,
          consent_whatsapp: draft.consent_whatsapp,
        },
      })
      setPatientCode(result.patient_code)
      phase = 'refresh_patient_profile'
      const profile = await refreshProfile()
      if (profile?.role === 'patient') {
        clearRegistrationDraft()
        navigate('/patient', { replace: true })
      } else {
        setError(`Your account was created with Patient ID ${result.patient_code}, but the portal could not load. Please sign in again.`)
      }
    } catch (submitError) {
      logAuthFailure(phase, submitError)
      if (phase === 'complete_patient_registration' && submitError instanceof TypeError) {
        setError('Supabase verified the OTP, but the clinic API could not be reached. Check Vercel VITE_API_URL and Railway CORS FRONTEND_URL. Your verified session is retained; after fixing CORS, click Complete registration without entering the OTP again.')
      } else if (phase === 'verify_signup_otp' && submitError instanceof TypeError) {
        setError('Could not reach Supabase Auth to verify the code. Check VITE_SUPABASE_URL and your connection, then try again.')
      } else if (submitError instanceof ApiError && submitError.code === 'PHONE_UNVERIFIED') {
        setError('Supabase accepted the OTP, but the backend does not see a confirmed phone. Keep this session and check that frontend and backend use the same Supabase project.')
      } else if (submitError instanceof ApiError && submitError.status === 401) {
        if (submitError.code === 'MISSING_BEARER_TOKEN') {
          setError('Your phone was verified, but the browser did not send the sign-in session to the clinic server. Refresh the page and try completing registration again.')
        } else if (submitError.code === 'SUPABASE_API_KEY_REJECTED') {
          setError('Supabase rejected the API key used by the backend. Check that backend SUPABASE_ANON_KEY is the project’s anon/publishable key (not a secret or service-role key), then restart the API.')
        } else if (submitError.code === 'TOKEN_PROJECT_MISMATCH') {
          setError('The session was issued by a different Supabase project than the backend is checking. Compare the project URL in both frontend/.env.local and backend/.env, then sign in again.')
        } else if (submitError.code === 'SUPABASE_TOKEN_EXPIRED') {
          setError('Your verified session expired before registration finished. Sign in again, then resume registration.')
        } else if (submitError.code === 'INVALID_SUPABASE_USER_RESPONSE') {
          setError('Supabase accepted your session, but the clinic server could not parse the returned account information. Please share this code with the developer: INVALID_SUPABASE_USER_RESPONSE.')
        } else if (submitError.code === 'INVALID_SUPABASE_SESSION') {
          setError('Your phone was verified, but Supabase rejected the session token sent to the clinic server. Check that both apps use the same project and that the token has not expired, then sign in again.')
        } else {
          setError(`Your phone was verified, but the clinic server rejected the Supabase session (${submitError.code}).`)
        }
      } else {
        setError(submitError instanceof Error ? submitError.message : 'Mobile verification could not be completed.')
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="MOBILE VERIFICATION" title={verified ? 'Complete your registration' : 'Check your phone'}>
      <p className="auth-description">
        {verified ? 'Your number is verified. Finish setting up your account.' : `Enter the six-digit code sent to ${draft.phone}.`}
      </p>
      {patientCode ? <FormSuccess>Your Patient ID is {patientCode}.</FormSuccess> : null}
      <form className="auth-form" onSubmit={submit}>
        {!verified ? <Input autoComplete="one-time-code" inputMode="numeric" label="Verification code" maxLength={6} minLength={6} name="token" pattern="[0-9]{6}" required /> : null}
        {notice ? <FormSuccess>{notice}</FormSuccess> : null}
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Verifying…' : verified ? 'Complete registration' : 'Verify and create account'}</Button>
      </form>
      {!verified ? (
        <Button disabled={busy || !isSupabaseConfigured} onClick={() => void resendCode()} type="button" variant="secondary">
          {busy ? 'Requesting…' : 'Resend code'}
        </Button>
      ) : null}
      <button className="auth-back" onClick={() => navigate('/register')} type="button"><ArrowLeft size={15} /> Edit registration details</button>
    </AuthFrame>
  )
}

export function StaffLoginPage() {
  const navigate = useNavigate()
  const { refreshProfile } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    const form = new FormData(event.currentTarget)
    const role = String(form.get('role') ?? '')
    const email = String(form.get('email') ?? '').trim()
    const password = String(form.get('password') ?? '')

    try {
      const session = await apiRequest<{ access_token: string; refresh_token: string }>('/auth/staff-login', {
        method: 'POST',
        body: { role, email, password },
      })
      const { error: sessionError } = await getSupabaseClient().auth.setSession(session)
      if (sessionError) throw sessionError
      const profile = await refreshProfile()
      if (!profile || profile.role !== role) {
        await getSupabaseClient().auth.signOut()
        throw new Error('Incorrect email, password or role.')
      }
      navigate(roleHome(profile.role), { replace: true })
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : 'Incorrect email, password or role.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AuthFrame eyebrow="STAFF ACCESS" title="Sign in to your workspace">
      <p className="auth-description">Staff accounts are created by the clinic administrator. Public staff registration is not available.</p>
      <form className="auth-form" onSubmit={submit}>
        <Select
          label="Work role"
          name="role"
          options={staffRoles}
          placeholder="Select your role"
          required
        />
        <Input autoComplete="username" label="Work email" name="email" type="email" required />
        <Input autoComplete="current-password" label="Password" name="password" type="password" required />
        {error ? <FormError>{error}</FormError> : null}
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Signing in…' : 'Sign in to staff panel'}</Button>
      </form>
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
      const { error: otpError } = await getSupabaseClient().auth.signInWithOtp({
        phone,
        options: { shouldCreateUser: false },
      })
      if (otpError && [400, 404, 422].includes(otpError.status ?? 0)) {
        setSent(true)
        return
      }
      if (otpError) throw otpError
      saveResetPhone(phone)
      navigate('/reset-password')
    } catch (submitError) {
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
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Requesting code…' : 'Send reset code'}</Button>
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
      const auth = getSupabaseClient().auth
      const { error: verifyError } = await auth.verifyOtp({ phone, token, type: 'sms' })
      if (verifyError) throw verifyError
      const { error: updateError } = await auth.updateUser({ password })
      if (updateError) throw updateError
      clearResetPhone()
      const profile = await refreshProfile()
      if (profile?.role !== 'patient') {
        await auth.signOut()
        throw new Error('Password reset could not be completed for this patient account.')
      }
      navigate('/patient', { replace: true })
    } catch (submitError) {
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
        <Button disabled={busy || !isSupabaseConfigured} type="submit">{busy ? 'Updating password…' : 'Verify code and update password'}</Button>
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
