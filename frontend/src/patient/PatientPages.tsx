import { useEffect, useRef, useState, type FormEvent } from 'react'
import { CalendarDays, Clock3, FileText, UserRound, X } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { ApiError, authenticatedApiRequest } from '../lib/api'

type PatientAppointment = {
  id: string
  doctor_id: string
  doctor_name: string
  speciality: string
  starts_at: string
  reason: string
  status: 'confirmed' | 'checked_in' | 'completed' | 'cancelled' | 'no_show'
}

type Doctor = {
  id: string
  full_name: string
  speciality: string
  consultation_fee_paise: number
}

type Slot = {
  starts_at: string
  label: string
  booked_count: number
  capacity: number
  is_available: boolean
}
type SlotSuggestion = Slot & { slot_date: string }

type PatientProfile = {
  id: string
  patient_code: string
  full_name: string
  phone: string
  email: string | null
  dob: string | null
  gender: string | null
  allergies: string
  conditions: string
  consent_ai: boolean
  consent_calls: boolean
  consent_whatsapp: boolean
}

type PatientReport = {
  id: string
  visit_code: string
  uploaded_at: string
  test_names: string[]
  ai_summary: string | null
}

type SignedReportURL = { url: string; expires_in_seconds: number }
type PatientVisitVerificationCode = {
  id: string
  purpose: 'lab' | 'pharmacy'
  code: string
  expires_at: string
}
type LabTestExplanation = {
  name: string
  value: string
  unit: string | null
  ref_low: number | null
  ref_high: number | null
  ref_text: string | null
  flag: 'Low' | 'Normal' | 'High' | 'Not flagged'
}
type ReportExplanation = {
  report_id: string
  tests: LabTestExplanation[]
  explanation: string
  summary: string
  disclaimer: string
  cached: boolean
}

const genderOptions = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'non_binary', label: 'Non-binary' },
  { value: 'prefer_not_to_say', label: 'Prefer not to say' },
  { value: 'unspecified', label: 'Unspecified' },
]

function localDate(daysAhead = 0) {
  const date = new Date()
  date.setDate(date.getDate() + daysAhead)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function formatAppointmentTime(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(value))
}

function formatSlotDate(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(`${value}T12:00:00+05:30`))
}

function statusLabel(status: PatientAppointment['status']) {
  return status.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

export function PatientHomePage() {
  const { profile } = useAuth()
  const [verificationCodes, setVerificationCodes] = useState<PatientVisitVerificationCode[]>([])
  const [verificationError, setVerificationError] = useState('')

  useEffect(() => {
    let active = true
    let requestInFlight = false
    const loadVerificationCodes = async () => {
      if (requestInFlight) return
      requestInFlight = true
      try {
        const codes = await authenticatedApiRequest<PatientVisitVerificationCode[]>('/me/verification-codes')
        if (active) {
          setVerificationCodes(codes)
          setVerificationError('')
        }
      } catch (requestError) {
        if (active) {
          setVerificationError(
            requestError instanceof Error ? requestError.message : 'Could not load visit verification codes.',
          )
        }
      } finally {
        requestInFlight = false
      }
    }

    void loadVerificationCodes()
    const refreshTimer = window.setInterval(() => void loadVerificationCodes(), 5000)
    return () => {
      active = false
      window.clearInterval(refreshTimer)
    }
  }, [])

  return (
    <div className="patient-page-grid">
      <section className="panel patient-home-panel">
        <p className="eyebrow">YOUR NEXT STEP</p>
        <h2>Plan your clinic visit</h2>
        <p>Choose a doctor and an available time. Your appointments and Patient ID stay connected to this account.</p>
        <Link className="button button--primary button--medium" to="/patient/appointments">
          <CalendarDays aria-hidden="true" size={15} /> View appointments
        </Link>
      </section>
      <section className="panel patient-detail-panel">
        <div className="patient-detail-panel__icon"><UserRound aria-hidden="true" size={17} /></div>
        <div>
          <p className="eyebrow">ACCOUNT</p>
          <h2>{profile?.full_name}</h2>
          <p>Your permanent Patient ID is shown at the top of this portal. Use it when you visit the clinic.</p>
          <Link className="patient-inline-link" to="/patient/profile">Review your profile</Link>
        </div>
      </section>
      <section aria-live="polite" className="panel patient-home-panel">
        <p className="eyebrow">LAB / PHARMACY</p>
        <h2>Visit verification code</h2>
        <p>When clinic staff requests a code, it appears here for five minutes. Share it only with the staff member assisting you.</p>
        {verificationError ? <p className="auth-alert auth-alert--error" role="alert">{verificationError}</p> : null}
        {verificationCodes.length === 0 && !verificationError ? <p>No active code request. This panel refreshes automatically.</p> : null}
        {verificationCodes.map((item) => (
          <div className="patient-verification-code" key={item.id}>
            <span>{item.purpose === 'lab' ? 'Laboratory' : 'Pharmacy'}</span>
            <strong className="patient-verification-code__value">{item.code}</strong>
            <span>Expires {formatAppointmentTime(item.expires_at)}</span>
          </div>
        ))}
      </section>
    </div>
  )
}

export function PatientAppointmentsPage() {
  const [appointments, setAppointments] = useState<PatientAppointment[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [bookingOpen, setBookingOpen] = useState(false)
  const [calling, setCalling] = useState(false)
  const [callMessage, setCallMessage] = useState('')

  async function loadAppointments() {
    setLoading(true)
    setError('')
    try {
      setAppointments(await authenticatedApiRequest<PatientAppointment[]>('/me/appointments'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load appointments.')
    } finally {
      setLoading(false)
    }
  }

  async function requestVoiceBookingCall() {
    setCalling(true)
    setError('')
    setCallMessage('')
    try {
      const result = await authenticatedApiRequest<{ status: 'requested' | 'mock'; message: string }>('/me/ai-call', {
        method: 'POST',
      })
      setCallMessage(result.message)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not request an appointment call.')
    } finally {
      setCalling(false)
    }
  }

  useEffect(() => {
    void loadAppointments()
  }, [])

  return (
    <>
      <div className="patient-page-heading">
        <div><h2>My appointments</h2><p>Upcoming visits and your appointment history.</p></div>
        <div className="patient-appointment-actions">
          <Button disabled={calling} onClick={() => void requestVoiceBookingCall()} variant="secondary">
            {calling ? 'Requesting call…' : 'Book by phone'}
          </Button>
          <Button onClick={() => setBookingOpen((open) => !open)}>
            <CalendarDays aria-hidden="true" size={15} /> {bookingOpen ? 'Close booking' : 'Book an appointment'}
          </Button>
        </div>
      </div>
      {bookingOpen ? <PatientBookingForm onBooked={() => { setBookingOpen(false); void loadAppointments() }} /> : null}
      {callMessage ? <p className="auth-alert auth-alert--success" role="status">{callMessage}</p> : null}
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading appointments…</p> : null}
      {!loading && !error && appointments.length === 0 ? (
        <section className="panel">
          <EmptyState
            action={<Button onClick={() => setBookingOpen(true)} size="small">Book an appointment</Button>}
            description="When you book a visit, its date and doctor will appear here."
            title="No appointments yet"
          />
        </section>
      ) : null}
      {!loading && appointments.length > 0 ? (
        <section aria-label="Appointments" className="panel patient-appointments-list">
          {appointments.map((appointment) => (
            <article className="patient-appointment-row" key={appointment.id}>
              <div className="patient-appointment-row__icon"><CalendarDays aria-hidden="true" size={17} /></div>
              <div className="patient-appointment-row__details">
                <strong>{appointment.doctor_name}</strong>
                <span>{appointment.speciality}{appointment.reason ? ` · ${appointment.reason}` : ''}</span>
              </div>
              <div className="patient-appointment-row__time">
                <span><Clock3 aria-hidden="true" size={14} /> {formatAppointmentTime(appointment.starts_at)}</span>
                <span className={`appointment-status appointment-status--${appointment.status}`}>{statusLabel(appointment.status)}</span>
              </div>
            </article>
          ))}
        </section>
      ) : null}
    </>
  )
}

function PatientBookingForm({ onBooked }: { onBooked: () => void }) {
  const [doctors, setDoctors] = useState<Doctor[]>([])
  const [doctorId, setDoctorId] = useState('')
  const [appointmentDate, setAppointmentDate] = useState(localDate(1))
  const [slots, setSlots] = useState<Slot[]>([])
  const [nextSlots, setNextSlots] = useState<SlotSuggestion[]>([])
  const [selectedSlot, setSelectedSlot] = useState('')
  const [reason, setReason] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const suggestionsLoadedFor = useRef('')

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<Doctor[]>('/doctors')
      .then((items) => {
        if (!active) return
        setDoctors(items)
        if (items[0]) setDoctorId(items[0].id)
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load doctors.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!doctorId || !appointmentDate) return
    let active = true
    const requestKey = `${doctorId}:${appointmentDate}`
    suggestionsLoadedFor.current = ''
    setSlots([])
    setNextSlots([])
    setSelectedSlot('')
    setError('')
    const loadSlots = () => {
      void authenticatedApiRequest<Slot[]>(
        `/doctors/${encodeURIComponent(doctorId)}/slots?date=${encodeURIComponent(appointmentDate)}`,
      )
        .then((items) => {
          if (!active) return
          setSlots(items)
          if (items.some((slot) => slot.is_available)) {
            setNextSlots([])
            suggestionsLoadedFor.current = ''
          } else if (suggestionsLoadedFor.current !== requestKey) {
            suggestionsLoadedFor.current = requestKey
            void authenticatedApiRequest<SlotSuggestion[]>(
              `/doctors/${encodeURIComponent(doctorId)}/slots/next?date=${encodeURIComponent(appointmentDate)}`,
            )
              .then((suggestions) => { if (active) setNextSlots(suggestions) })
              .catch((requestError: unknown) => {
                if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load upcoming times.')
              })
          }
        })
        .catch((requestError: unknown) => {
          if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load available times.')
        })
    }
    loadSlots()
    const refreshTimer = window.setInterval(loadSlots, 10_000)
    return () => {
      active = false
      window.clearInterval(refreshTimer)
    }
  }, [doctorId, appointmentDate])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedSlot) {
      setError('Choose an available appointment time.')
      return
    }
    if (!slots.some((slot) => slot.starts_at === selectedSlot && slot.is_available)) {
      setError('This slot is full. Choose one of the next available times shown below.')
      setSelectedSlot('')
      return
    }

    setSaving(true)
    setError('')
    try {
      await authenticatedApiRequest<PatientAppointment>('/me/appointments', {
        method: 'POST',
        body: { doctor_id: doctorId, starts_at: selectedSlot, reason },
      })
      onBooked()
    } catch (requestError) {
      if (requestError instanceof ApiError && requestError.code === 'SLOT_FULL') {
        setSelectedSlot('')
        setError('This slot is full. The latest available times are shown below.')
        try {
          const latestSlots = await authenticatedApiRequest<Slot[]>(
            `/doctors/${encodeURIComponent(doctorId)}/slots?date=${encodeURIComponent(appointmentDate)}`,
          )
          setSlots(latestSlots)
          if (!latestSlots.some((slot) => slot.is_available)) {
            suggestionsLoadedFor.current = `${doctorId}:${appointmentDate}`
            setNextSlots(await authenticatedApiRequest<SlotSuggestion[]>(
              `/doctors/${encodeURIComponent(doctorId)}/slots/next?date=${encodeURIComponent(appointmentDate)}`,
            ))
          }
        } catch (refreshError) {
          setError(`This slot is full, and availability could not be refreshed: ${refreshError instanceof Error ? refreshError.message : 'Please refresh and try again.'}`)
        }
      } else {
        setError(requestError instanceof Error ? requestError.message : 'Could not book this appointment.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="panel patient-booking-form" onSubmit={(event) => void submit(event)}>
      <div className="patient-page-heading"><div><h2>Book a visit</h2><p>Select an active doctor and an open time.</p></div></div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {loading ? <p className="patient-state">Loading doctors…</p> : null}
      {!loading && doctors.length === 0 ? <p className="patient-state">No doctors are available right now.</p> : null}
      {doctors.length > 0 ? (
        <>
          <div className="patient-booking-fields">
            <Select
              label="Doctor"
              name="doctor"
              onChange={(event) => setDoctorId(event.target.value)}
              options={doctors.map((doctor) => ({
                value: doctor.id,
                label: `${doctor.full_name} · ${doctor.speciality} · ₹${(doctor.consultation_fee_paise / 100).toLocaleString('en-IN')}`,
              }))}
              value={doctorId}
            />
            <Input
              label="Appointment date"
              min={localDate()}
              name="appointment_date"
              onChange={(event) => setAppointmentDate(event.target.value)}
              type="date"
              value={appointmentDate}
            />
          </div>
          <fieldset className="slot-picker">
            <legend>Appointment times</legend>
            {slots.length === 0 ? <p className="patient-state">No open times for this date. Try another date.</p> : null}
            {slots.length > 0 && !slots.some((slot) => slot.is_available) ? <p className="patient-state">All times for this date are full. Choose another date.</p> : null}
            <p className="patient-state">Availability refreshes automatically every 10 seconds.</p>
            <div className="slot-picker__options">
              {[...slots.filter((slot) => slot.is_available), ...slots.filter((slot) => !slot.is_available)].map((slot) => (
                <label className={`${selectedSlot === slot.starts_at ? 'slot-option slot-option--selected' : 'slot-option'}${slot.is_available ? '' : ' slot-option--full'}`} key={slot.starts_at}>
                  <input
                    checked={selectedSlot === slot.starts_at}
                    disabled={!slot.is_available}
                    name="appointment_slot"
                    onChange={() => setSelectedSlot(slot.starts_at)}
                    type="radio"
                    value={slot.starts_at}
                  />
                  <span>{slot.label}</span>
                  {slot.is_available
                    ? <small>{slot.booked_count}/{slot.capacity} booked</small>
                    : <small className="slot-option__full-label"><X aria-hidden="true" size={13} /> This slot is full</small>}
                </label>
              ))}
            </div>
          </fieldset>
          {nextSlots.length > 0 ? (
            <section aria-label="Next available appointment times" className="slot-suggestions">
              <strong>Next available slots</strong>
              <p>All times on this date are full. Select a suggestion to view that day’s availability.</p>
              <div>
                {nextSlots.map((slot) => (
                  <Button
                    key={slot.starts_at}
                    onClick={() => setAppointmentDate(slot.slot_date)}
                    size="small"
                    type="button"
                    variant="secondary"
                  >
                    {formatSlotDate(slot.slot_date)} · {slot.label}
                  </Button>
                ))}
              </div>
            </section>
          ) : null}
          <Input
            label="Reason for visit"
            maxLength={500}
            name="reason"
            onChange={(event) => setReason(event.target.value)}
            placeholder="Briefly describe what you need help with"
            value={reason}
          />
          <div className="patient-form-actions">
            <Button disabled={saving || loading || !selectedSlot || !slots.some((slot) => slot.starts_at === selectedSlot && slot.is_available)} type="submit">{saving ? 'Booking…' : 'Confirm appointment'}</Button>
          </div>
        </>
      ) : null}
    </form>
  )
}

export function PatientProfilePage() {
  const { refreshProfile } = useAuth()
  const [profile, setProfile] = useState<PatientProfile | null>(null)
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [dob, setDob] = useState('')
  const [gender, setGender] = useState('prefer_not_to_say')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [consentSaving, setConsentSaving] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<PatientProfile>('/me/profile')
      .then((result) => {
        if (!active) return
        setProfile(result)
        setFullName(result.full_name)
        setEmail(result.email ?? '')
        setDob(result.dob ?? '')
        setGender(result.gender ?? 'prefer_not_to_say')
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load your profile.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaving(true)
    setSaved(false)
    setError('')
    try {
      const updated = await authenticatedApiRequest<PatientProfile>('/me/profile', {
        method: 'POST',
        body: { full_name: fullName, email, dob, gender },
      })
      setProfile(updated)
      await refreshProfile()
      setSaved(true)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save your profile.')
    } finally {
      setSaving(false)
    }
  }

  async function updateAIConsent(consentAI: boolean) {
    if (!profile) return
    setConsentSaving(true)
    setError('')
    setSaved(false)
    try {
      const result = await authenticatedApiRequest<{ consent_ai: boolean }>('/me/consents/ai', {
        method: 'POST',
        body: { consent_ai: consentAI },
      })
      setProfile({ ...profile, consent_ai: result.consent_ai })
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not update AI-processing consent.')
    } finally {
      setConsentSaving(false)
    }
  }

  async function updateCommunicationConsents(consentCalls: boolean, consentWhatsapp: boolean) {
    if (!profile) return
    setConsentSaving(true)
    setError('')
    try {
      const updated = await authenticatedApiRequest<{ consent_calls: boolean; consent_whatsapp: boolean }>(
        '/me/consents/communications',
        { method: 'POST', body: { consent_calls: consentCalls, consent_whatsapp: consentWhatsapp } },
      )
      setProfile({ ...profile, ...updated })
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not update communication consent.')
    } finally {
      setConsentSaving(false)
    }
  }

  if (loading) return <p className="patient-state" aria-live="polite">Loading your profile…</p>
  if (!profile && error) return <p className="auth-alert auth-alert--error" role="alert">{error}</p>

  return (
    <form className="panel patient-profile-form" onSubmit={(event) => void submit(event)}>
      <div className="patient-page-heading"><div><h2>Personal details</h2><p>Keep your account details up to date. Your verified mobile number cannot be changed here.</p></div></div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {saved ? <p className="auth-alert auth-alert--success" role="status">Profile saved.</p> : null}
      {profile ? <p className="patient-profile-id">Patient ID <strong>{profile.patient_code}</strong> · Verified mobile <strong>{profile.phone}</strong></p> : null}
      <div className="patient-profile-fields">
        <Input label="Full name" maxLength={160} name="full_name" onChange={(event) => setFullName(event.target.value)} required value={fullName} />
        <Input label="Email" name="email" onChange={(event) => setEmail(event.target.value)} required type="email" value={email} />
        <Input label="Date of birth" name="dob" onChange={(event) => setDob(event.target.value)} required type="date" value={dob} />
        <Select label="Gender" name="gender" onChange={(event) => setGender(event.target.value)} options={genderOptions} value={gender} />
      </div>
      {profile ? (
        <div className="patient-health-details">
          <div><span>Allergies</span><strong>{profile.allergies || 'None recorded'}</strong></div>
          <div><span>Conditions</span><strong>{profile.conditions || 'None recorded'}</strong></div>
        </div>
      ) : null}
      {profile ? (
        <section className="patient-ai-consent" aria-labelledby="ai-consent-heading">
          <div>
            <h3 id="ai-consent-heading">AI report explanations (optional)</h3>
            <p>
              If enabled, readable report text is extracted, common identifying details are redacted,
              and the remaining text is sent to Google Gemini to explain your results. You can withdraw
              consent at any time. This feature does not diagnose or replace your doctor.
            </p>
          </div>
          <label className="patient-ai-consent__choice">
            <input
              checked={profile.consent_ai}
              disabled={consentSaving}
              onChange={(event) => void updateAIConsent(event.target.checked)}
              type="checkbox"
            />
            <span>{consentSaving ? 'Updating consent…' : 'I agree to AI processing of my lab report text'}</span>
          </label>
        </section>
      ) : null}
      {profile ? (
        <section className="patient-ai-consent" aria-labelledby="communication-consent-heading">
          <div>
            <h3 id="communication-consent-heading">Appointment calls and WhatsApp (optional)</h3>
            <p>
              Automated booking calls use speech recognition and send the resulting transcript to the
              clinic's configured AI provider (Groq or Mistral) to understand your spoken choices;
              transcripts are not saved by SmartClinic. WhatsApp is used for verification codes, clinic
              updates, and reminders.
              You can withdraw either permission at any time.
            </p>
          </div>
          <label className="patient-ai-consent__choice">
            <input
              checked={profile.consent_calls}
              disabled={consentSaving}
              onChange={(event) => void updateCommunicationConsents(event.target.checked, profile.consent_whatsapp)}
              type="checkbox"
            />
            <span>Allow appointment calls and speech parsing</span>
          </label>
          <label className="patient-ai-consent__choice">
            <input
              checked={profile.consent_whatsapp}
              disabled={consentSaving}
              onChange={(event) => void updateCommunicationConsents(profile.consent_calls, event.target.checked)}
              type="checkbox"
            />
            <span>Allow verification codes, clinic updates, and reminders on WhatsApp</span>
          </label>
        </section>
      ) : null}
      <div className="patient-form-actions"><Button disabled={saving} type="submit">{saving ? 'Saving…' : 'Save profile'}</Button></div>
    </form>
  )
}

export function PatientPlaceholderPage({ title }: { title: string }) {
  return (
    <section className="panel">
      <EmptyState description={`${title} will be added in a later phase. Your account and appointment features are available now.`} title={`${title} is not available yet`} />
    </section>
  )
}

export function PatientReportsPage() {
  const [reports, setReports] = useState<PatientReport[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [openingReport, setOpeningReport] = useState('')
  const [explainingReport, setExplainingReport] = useState('')
  const [explanations, setExplanations] = useState<Record<string, ReportExplanation>>({})

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<PatientReport[]>('/me/reports')
      .then((result) => {
        if (active) setReports(result)
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load reports.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [])

  async function openReport(reportId: string) {
    setOpeningReport(reportId)
    setError('')
    try {
      const signed = await authenticatedApiRequest<SignedReportURL>(`/me/reports/${reportId}/download-url`)
      window.location.assign(signed.url)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not open this report.')
      setOpeningReport('')
    }

  }

  async function explainReport(reportId: string) {
    setExplainingReport(reportId)
    setError('')
    try {
      const result = await authenticatedApiRequest<ReportExplanation>(`/me/reports/${reportId}/explain`, {
        method: 'POST',
      })
      setExplanations((current) => ({ ...current, [reportId]: result }))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not explain this report.')
    } finally {
      setExplainingReport('')
    }
  }

  return (
    <section className="panel patient-reports-panel">
      <div className="patient-page-heading">
        <div><h2>Laboratory reports</h2><p>Your clinic reports are private and available through secure, expiring links.</p></div>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading reports…</p> : null}
      {!loading && reports.length === 0 ? <p className="patient-state">No laboratory reports are available yet.</p> : null}
      {!loading && reports.length > 0 ? (
        <div className="patient-report-list">
          {reports.map((report) => (
            <article className="patient-report-card" key={report.id}>
              <div className="patient-report-card__icon"><FileText aria-hidden="true" size={18} /></div>
              <div className="patient-report-card__details">
                <strong>{report.test_names.join(', ') || 'Laboratory report'}</strong>
                <span>Visit {report.visit_code} · {new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium' }).format(new Date(report.uploaded_at))}</span>
                {report.ai_summary ? <p>{report.ai_summary}</p> : null}
              </div>
              <div className="patient-report-card__actions">
                <Button disabled={openingReport === report.id} onClick={() => void openReport(report.id)} size="small" variant="secondary">
                  {openingReport === report.id ? 'Opening…' : 'View PDF'}
                </Button>
                <Button disabled={explainingReport === report.id} onClick={() => void explainReport(report.id)} size="small">
                  {explainingReport === report.id ? 'Explaining…' : explanations[report.id] ? 'Refresh explanation' : 'Explain report'}
                </Button>
              </div>
              {explanations[report.id] ? (
                <section className="patient-report-explanation" aria-label="AI report explanation">
                  <div className="patient-report-explanation__header">
                    <h3>Report explanation</h3>
                    {explanations[report.id].cached ? <span className="patient-report-explanation__cache">Saved explanation</span> : null}
                  </div>
                  {explanations[report.id].tests.length ? (
                    <ul>
                      {explanations[report.id].tests.map((test, index) => (
                        <li key={`${test.name}-${index}`}>
                          <strong>{test.name}</strong>: {test.value}{test.unit ? ` ${test.unit}` : ''} — <span className={`report-flag report-flag--${test.flag.toLowerCase().replace(' ', '-')}`}>{test.flag}</span>
                          {test.ref_low !== null || test.ref_high !== null || test.ref_text ? (
                            <small>
                              Reference: {test.ref_low ?? '—'}–{test.ref_high ?? '—'}
                              {test.ref_text ? ` · ${test.ref_text}` : ''}
                            </small>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  <div className="patient-report-explanation__overview">
                    <h4>Summary</h4>
                    <p>{explanations[report.id].summary}</p>
                    <p>{explanations[report.id].explanation}</p>
                  </div>
                  <p className="patient-report-explanation__disclaimer">{explanations[report.id].disclaimer}</p>
                </section>
              ) : null}
            </article>
          ))}
        </div>
      ) : null}
    </section>
  )
}
