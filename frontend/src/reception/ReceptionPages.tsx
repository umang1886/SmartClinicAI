import { useEffect, useState, type FormEvent } from 'react'
import { CalendarDays, Search, UserPlus, X } from 'lucide-react'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { ApiError, authenticatedApiRequest } from '../lib/api'

type Patient = {
  id: string
  patient_code: string
  full_name: string
  phone: string
  email: string | null
  dob: string | null
}

type Doctor = { id: string; full_name: string; speciality: string; consultation_fee_paise: number }
type Slot = {
  starts_at: string
  label: string
  booked_count: number
  capacity: number
  is_available: boolean
}
type Appointment = {
  id: string
  patient_id: string
  patient_code: string
  patient_name: string
  patient_phone: string
  doctor_id: string
  doctor_name: string
  speciality: string
  starts_at: string
  reason: string
  status: string
  cancellation_reason: string | null
}

type VisitCheckIn = {
  id: string
  visit_code: string
  patient_name: string
  token_no: number
  visit_date: string
}

const genderOptions = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'non_binary', label: 'Non-binary' },
  { value: 'prefer_not_to_say', label: 'Prefer not to say' },
  { value: 'unspecified', label: 'Unspecified' },
]

function localDate() {
  const date = new Date()
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(value))
}

export function ReceptionPatientsPage() {
  const [query, setQuery] = useState('')
  const [patients, setPatients] = useState<Patient[]>([])
  const [searching, setSearching] = useState(false)
  const [registering, setRegistering] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [createdPatient, setCreatedPatient] = useState<Patient | null>(null)
  const [walkInPatient, setWalkInPatient] = useState<Patient | null>(null)
  const [walkInDoctorId, setWalkInDoctorId] = useState('')
  const [doctors, setDoctors] = useState<Doctor[]>([])
  const [checkInMessage, setCheckInMessage] = useState('')
  const [error, setError] = useState('')
  const [fullName, setFullName] = useState('')
  const [phone, setPhone] = useState('')
  const [email, setEmail] = useState('')
  const [dob, setDob] = useState('')
  const [gender, setGender] = useState('prefer_not_to_say')
  const [consentWhatsapp, setConsentWhatsapp] = useState(false)

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<Doctor[]>('/doctors')
      .then((items) => {
        if (!active) return
        setDoctors(items)
        if (items[0]) setWalkInDoctorId(items[0].id)
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load doctors.')
      })
    return () => { active = false }
  }, [])

  async function search(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (query.trim().length < 2) {
      setError('Enter at least two characters to search.')
      setPatients([])
      return
    }
    setSearching(true)
    setError('')
    setCreatedPatient(null)
    try {
      setPatients(await authenticatedApiRequest<Patient[]>(`/reception/patients?query=${encodeURIComponent(query.trim())}`))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not search patients.')
    } finally {
      setSearching(false)
    }
  }

  async function createWalkIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setRegistering(true)
    setError('')
    setCreatedPatient(null)
    try {
      const created = await authenticatedApiRequest<Patient>('/reception/patients', {
        method: 'POST',
        body: {
          full_name: fullName,
          phone: phone.trim().replace(/[\s()-]/g, ''),
          email: email || null,
          dob: dob || null,
          gender,
          consent_whatsapp: consentWhatsapp,
        },
      })
      setCreatedPatient(created)
      setPatients([created])
      setQuery(created.patient_code)
      setFullName('')
      setPhone('')
      setEmail('')
      setDob('')
      setGender('prefer_not_to_say')
      setConsentWhatsapp(false)
      setShowForm(false)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not register the walk-in patient.')
    } finally {
      setRegistering(false)
    }
  }

  async function checkInWalkIn() {
    if (!walkInPatient || !walkInDoctorId) return
    setRegistering(true)
    setError('')
    setCheckInMessage('')
    try {
      const visit = await authenticatedApiRequest<VisitCheckIn>('/reception/visits/check-in', {
        method: 'POST',
        body: { patient_id: walkInPatient.id, doctor_id: walkInDoctorId },
      })
      setCheckInMessage(`${visit.patient_name} checked in. Visit ID ${visit.visit_code}; queue token ${visit.token_no}.`)
      setWalkInPatient(null)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not check in this patient.')
    } finally {
      setRegistering(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Patients</h1><p className="page-heading__subtitle">Search by Patient ID, mobile number or name, or register a walk-in.</p></div>
        <Button onClick={() => { setShowForm((open) => !open); setError('') }}>
          <UserPlus aria-hidden="true" size={15} /> {showForm ? 'Close form' : 'Register walk-in'}
        </Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {createdPatient ? (
        <p className="auth-alert auth-alert--success" role="status">
          Walk-in registered. Patient ID: <strong>{createdPatient.patient_code}</strong>. If they create an account later with this verified mobile, the same ID will be linked.
        </p>
      ) : null}
      {checkInMessage ? <p className="auth-alert auth-alert--success" role="status">{checkInMessage}</p> : null}
      {walkInPatient ? (
        <section className="panel walk-in-checkin">
          <div><h2>Check in walk-in</h2><p>{walkInPatient.full_name} · {walkInPatient.patient_code}</p></div>
          <Select
            label="Doctor"
            name="walk_in_doctor"
            onChange={(event) => setWalkInDoctorId(event.target.value)}
            options={doctors.map((doctor) => ({ value: doctor.id, label: `${doctor.full_name} · ${doctor.speciality}` }))}
            value={walkInDoctorId}
          />
          <div className="reception-form__actions">
            <Button onClick={() => setWalkInPatient(null)} type="button" variant="secondary">Cancel</Button>
            <Button disabled={registering || !walkInDoctorId} onClick={() => void checkInWalkIn()} type="button">{registering ? 'Checking in…' : 'Check in patient'}</Button>
          </div>
        </section>
      ) : null}
      {showForm ? (
        <form className="panel reception-form" onSubmit={(event) => void createWalkIn(event)}>
          <div className="panel__header"><div><h2>Register walk-in patient</h2><p className="panel__subheading">The patient receives a permanent Patient ID.</p></div></div>
          <div className="reception-form__fields">
            <Input label="Full name" name="full_name" onChange={(event) => setFullName(event.target.value)} required value={fullName} />
            <Input hint="Include + and the country code, for example +91." label="Mobile number" name="phone" onChange={(event) => setPhone(event.target.value)} placeholder="+91…" required type="tel" value={phone} />
            <Input label="Email (optional)" name="email" onChange={(event) => setEmail(event.target.value)} type="email" value={email} />
            <Input label="Date of birth (optional)" name="dob" onChange={(event) => setDob(event.target.value)} type="date" value={dob} />
            <Select label="Gender" name="gender" onChange={(event) => setGender(event.target.value)} options={genderOptions} value={gender} />
          </div>
          <label className="patient-ai-consent__choice">
            <input checked={consentWhatsapp} onChange={(event) => setConsentWhatsapp(event.target.checked)} type="checkbox" />
            <span>Patient agrees to receive verification codes and clinic updates on WhatsApp</span>
          </label>
          <div className="reception-form__actions"><Button disabled={registering} type="submit">{registering ? 'Registering…' : 'Register patient'}</Button></div>
        </form>
      ) : null}
      <form className="panel reception-search" onSubmit={(event) => void search(event)}>
        <div className="reception-search__input"><Input label="Search patients" name="query" onChange={(event) => setQuery(event.target.value)} placeholder="Patient ID, mobile number or name" value={query} /></div>
        <Button disabled={searching} type="submit"><Search aria-hidden="true" size={15} /> {searching ? 'Searching…' : 'Search'}</Button>
      </form>
      {patients.length === 0 && !searching ? (
        <section className="panel"><EmptyState description="Search using a Patient ID, mobile number or part of a name." title="Search the patient directory" /></section>
      ) : null}
      {patients.length > 0 ? (
        <section aria-label="Patient search results" className="panel reception-table-panel">
          <div className="reception-table">
            <div className="reception-table__head reception-table__head--patients"><span>Patient</span><span>Mobile</span><span>Date of birth</span><span>Action</span></div>
            {patients.map((patient) => (
              <article className="reception-table__row reception-table__row--patients" key={patient.id}>
                <div><strong>{patient.full_name}</strong><span>{patient.patient_code}</span></div>
                <span>{patient.phone}</span>
                <span>{patient.dob ?? 'Not recorded'}</span>
                <Button onClick={() => { setWalkInPatient(patient); setCheckInMessage('') }} size="small" type="button" variant="secondary">Walk-in check-in</Button>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </>
  )
}

export function ReceptionAppointmentsPage() {
  const [appointmentDate, setAppointmentDate] = useState(localDate())
  const [appointments, setAppointments] = useState<Appointment[]>([])
  const [doctors, setDoctors] = useState<Doctor[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<Appointment | null>(null)
  const [patientQuery, setPatientQuery] = useState('')
  const [patientResults, setPatientResults] = useState<Patient[]>([])
  const [selectedPatient, setSelectedPatient] = useState<Patient | null>(null)
  const [doctorId, setDoctorId] = useState('')
  const [slotDate, setSlotDate] = useState(localDate())
  const [slots, setSlots] = useState<Slot[]>([])
  const [selectedSlot, setSelectedSlot] = useState('')
  const [reason, setReason] = useState('')
  const [checkInMessage, setCheckInMessage] = useState('')

  async function loadAppointments(showLoading = true) {
    if (showLoading) {
      setLoading(true)
      setError('')
    }
    try {
      setAppointments(await authenticatedApiRequest<Appointment[]>(
        `/reception/appointments?date=${encodeURIComponent(appointmentDate)}`,
      ))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load appointments.')
    } finally {
      if (showLoading) setLoading(false)
    }
  }

  useEffect(() => {
    void loadAppointments()
    const refreshTimer = window.setInterval(() => { void loadAppointments(false) }, 10_000)
    return () => window.clearInterval(refreshTimer)
  }, [appointmentDate])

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
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!formOpen || !doctorId || !slotDate) return
    let active = true
    setSlots([])
    setSelectedSlot('')
    const loadSlots = () => {
      void authenticatedApiRequest<Slot[]>(
        `/doctors/${encodeURIComponent(doctorId)}/slots?date=${encodeURIComponent(slotDate)}`,
      )
        .then((items) => {
          if (!active) return
          const currentAppointmentSlot = editing?.starts_at
          setSlots(items.map((slot) => {
            if (!currentAppointmentSlot || new Date(slot.starts_at).getTime() !== new Date(currentAppointmentSlot).getTime()) return slot
            const bookedCount = Math.max(0, slot.booked_count - 1)
            return { ...slot, booked_count: bookedCount, is_available: bookedCount < slot.capacity }
          }))
        })
        .catch((requestError: unknown) => {
          if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load time slots.')
        })
    }
    loadSlots()
    const refreshTimer = window.setInterval(loadSlots, 10_000)
    return () => {
      active = false
      window.clearInterval(refreshTimer)
    }
  }, [doctorId, slotDate, editing, formOpen])

  function startCreate() {
    setEditing(null)
    setSelectedPatient(null)
    setPatientQuery('')
    setPatientResults([])
    setDoctorId(doctors[0]?.id ?? '')
    setSlotDate(appointmentDate)
    setReason('')
    setSelectedSlot('')
    setFormOpen(true)
    setError('')
  }

  function startReschedule(appointment: Appointment) {
    setEditing(appointment)
    setSelectedPatient({
      id: appointment.patient_id,
      patient_code: appointment.patient_code,
      full_name: appointment.patient_name,
      phone: appointment.patient_phone,
      email: null,
      dob: null,
    })
    setDoctorId(appointment.doctor_id)
    setSlotDate(appointmentDate)
    setSelectedSlot('')
    setFormOpen(true)
    setError('')
  }

  async function searchPatient(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (patientQuery.trim().length < 2) {
      setError('Enter at least two characters to find a patient.')
      return
    }
    setError('')
    try {
      setPatientResults(await authenticatedApiRequest<Patient[]>(
        `/reception/patients?query=${encodeURIComponent(patientQuery.trim())}`,
      ))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not search patients.')
    }
  }

  async function submitAppointment() {
    if (!selectedSlot || (!editing && !selectedPatient)) {
      setError('Choose a patient and an available appointment time.')
      return
    }
    if (!slots.some((slot) => slot.starts_at === selectedSlot && slot.is_available)) {
      setSelectedSlot('')
      setError('This slot is full. Choose one of the next available times shown below.')
      return
    }
    setSaving(true)
    setError('')
    try {
      if (editing) {
        await authenticatedApiRequest<Appointment>(`/reception/appointments/${encodeURIComponent(editing.id)}/reschedule`, {
          method: 'POST',
          body: { doctor_id: doctorId, starts_at: selectedSlot },
        })
      } else {
        await authenticatedApiRequest<Appointment>('/reception/appointments', {
          method: 'POST',
          body: { patient_id: selectedPatient?.id, doctor_id: doctorId, starts_at: selectedSlot, reason },
        })
      }
      setFormOpen(false)
      setEditing(null)
      await loadAppointments()
    } catch (requestError) {
      if (requestError instanceof ApiError && requestError.code === 'SLOT_FULL') {
        setSelectedSlot('')
        setError('This slot is full. The latest available times are shown below.')
        if (doctorId && slotDate) {
          try {
            const latestSlots = await authenticatedApiRequest<Slot[]>(
              `/doctors/${encodeURIComponent(doctorId)}/slots?date=${encodeURIComponent(slotDate)}`,
            )
            const currentAppointmentSlot = editing?.starts_at
            setSlots(latestSlots.map((slot) => {
              if (!currentAppointmentSlot || new Date(slot.starts_at).getTime() !== new Date(currentAppointmentSlot).getTime()) return slot
              const bookedCount = Math.max(0, slot.booked_count - 1)
              return { ...slot, booked_count: bookedCount, is_available: bookedCount < slot.capacity }
            }))
          } catch (refreshError) {
            setError(`This slot is full, and availability could not be refreshed: ${refreshError instanceof Error ? refreshError.message : 'Please refresh and try again.'}`)
          }
        }
      } else {
        setError(requestError instanceof Error ? requestError.message : 'Could not save the appointment.')
      }
    } finally {
      setSaving(false)
    }
  }

  async function cancel(appointment: Appointment) {
    if (!window.confirm(`Cancel ${appointment.patient_name}'s appointment?`)) return
    setError('')
    try {
      await authenticatedApiRequest<Appointment>(`/reception/appointments/${encodeURIComponent(appointment.id)}/cancel`, {
        method: 'POST',
        body: { reason: 'Cancelled by clinic.' },
      })
      if (doctorId && slotDate) {
        setSlots(await authenticatedApiRequest<Slot[]>(
          `/doctors/${encodeURIComponent(doctorId)}/slots?date=${encodeURIComponent(slotDate)}`,
        ))
      }
      await loadAppointments()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not cancel the appointment.')
    }
  }

  async function checkIn(appointment: Appointment) {
    setError('')
    setCheckInMessage('')
    try {
      const visit = await authenticatedApiRequest<VisitCheckIn>('/reception/visits/check-in', {
        method: 'POST',
        body: { appointment_id: appointment.id },
      })
      setCheckInMessage(`${visit.patient_name} checked in. Visit ID ${visit.visit_code}; queue token ${visit.token_no}.`)
      await loadAppointments()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not check in this appointment.')
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Appointments</h1><p className="page-heading__subtitle">Create, reschedule and cancel confirmed appointments.</p></div>
        <Button onClick={startCreate}><CalendarDays aria-hidden="true" size={15} /> New appointment</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {checkInMessage ? <p className="auth-alert auth-alert--success" role="status">{checkInMessage}</p> : null}
      {formOpen ? (
        <div className="panel reception-form">
          <div className="panel__header"><div><h2>{editing ? 'Reschedule appointment' : 'Book appointment'}</h2><p className="panel__subheading">{editing ? `For ${editing.patient_name}` : 'Search for the patient, then select an open doctor slot.'}</p></div></div>
          {!editing ? (
            <>
              {selectedPatient ? (
                <div className="selected-patient">
                  <div><strong>{selectedPatient.full_name}</strong><span>{selectedPatient.patient_code} · {selectedPatient.phone}</span></div>
                  <Button onClick={() => setSelectedPatient(null)} size="small" type="button" variant="secondary">Change</Button>
                </div>
              ) : (
                <>
                  <form className="patient-lookup" onSubmit={(event) => void searchPatient(event)}>
                    <Input label="Find patient" name="patient_search" onChange={(event) => setPatientQuery(event.target.value)} placeholder="Patient ID, mobile number or name" value={patientQuery} />
                    <Button type="submit" variant="secondary"><Search aria-hidden="true" size={14} /> Find</Button>
                  </form>
                  {patientResults.length > 0 ? (
                    <div className="patient-lookup-results">
                      {patientResults.map((patient) => (
                        <button className="patient-lookup-result" key={patient.id} onClick={() => { setSelectedPatient(patient); setPatientResults([]) }} type="button">
                          <strong>{patient.full_name}</strong><span>{patient.patient_code} · {patient.phone}</span>
                        </button>
                      ))}
                    </div>
                  ) : null}
                </>
              )}
            </>
          ) : null}
          <div className="reception-form__fields">
            <Select
              label="Doctor"
              name="doctor"
              onChange={(event) => setDoctorId(event.target.value)}
              options={doctors.map((doctor) => ({ value: doctor.id, label: `${doctor.full_name} · ${doctor.speciality}` }))}
              value={doctorId}
            />
            <Input label="Appointment date" min={localDate()} name="slot_date" onChange={(event) => setSlotDate(event.target.value)} type="date" value={slotDate} />
            {!editing ? <Input label="Reason for visit" name="reason" onChange={(event) => setReason(event.target.value)} value={reason} /> : null}
          </div>
          <fieldset className="slot-picker">
            <legend>Appointment times</legend>
            {slots.length === 0 ? <p className="patient-state">No open times for this date. Try another date.</p> : null}
            {slots.length > 0 && !slots.some((slot) => slot.is_available) ? <p className="patient-state">All times for this date are full. Choose another date.</p> : null}
            <p className="patient-state">Availability refreshes automatically every 10 seconds.</p>
            <div className="slot-picker__options">
              {[...slots.filter((slot) => slot.is_available), ...slots.filter((slot) => !slot.is_available)].map((slot) => (
                <label className={`${selectedSlot === slot.starts_at ? 'slot-option slot-option--selected' : 'slot-option'}${slot.is_available ? '' : ' slot-option--full'}`} key={slot.starts_at}>
                  <input checked={selectedSlot === slot.starts_at} disabled={!slot.is_available} name="reception_slot" onChange={() => setSelectedSlot(slot.starts_at)} type="radio" value={slot.starts_at} />
                  <span>{slot.label}</span>
                  {slot.is_available
                    ? <small>{slot.booked_count}/{slot.capacity} booked</small>
                    : <small className="slot-option__full-label"><X aria-hidden="true" size={13} /> This slot is full</small>}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="reception-form__actions">
            <Button onClick={() => { setFormOpen(false); setEditing(null) }} type="button" variant="secondary">Close</Button>
            <Button disabled={saving || !selectedSlot || !slots.some((slot) => slot.starts_at === selectedSlot && slot.is_available) || (!editing && !selectedPatient)} onClick={() => void submitAppointment()} type="button">{saving ? 'Saving…' : editing ? 'Save new time' : 'Confirm appointment'}</Button>
          </div>
        </div>
      ) : null}
      <section className="panel reception-filter">
        <Input label="Appointments for" name="appointment_date" onChange={(event) => setAppointmentDate(event.target.value)} type="date" value={appointmentDate} />
      </section>
      {loading ? <p className="patient-state" aria-live="polite">Loading appointments…</p> : null}
      {!loading && appointments.length === 0 ? (
        <section className="panel"><EmptyState description="No appointments are scheduled for this date." title="No appointments" /></section>
      ) : null}
      {!loading && appointments.length > 0 ? (
        <section aria-label="Appointments" className="panel reception-table-panel">
          <div className="reception-table reception-table--appointments">
            <div className="reception-table__head"><span>Patient</span><span>Time</span><span>Doctor</span><span>Status</span><span>Actions</span></div>
            {appointments.map((appointment) => (
              <article className="reception-table__row" key={appointment.id}>
                <div><strong>{appointment.patient_name}</strong><span>{appointment.patient_code} · {appointment.patient_phone}</span></div>
                <span>{formatTime(appointment.starts_at)}</span>
                <div><strong>{appointment.doctor_name}</strong><span>{appointment.speciality}</span></div>
                <span className={`appointment-status appointment-status--${appointment.status}`}>{appointment.status.replaceAll('_', ' ')}</span>
                <div className="reception-table__actions">
                  {appointment.status === 'confirmed' ? (
                    <>
                      {appointmentDate === localDate() ? <Button onClick={() => void checkIn(appointment)} size="small" type="button">Check in</Button> : null}
                      <Button onClick={() => startReschedule(appointment)} size="small" type="button" variant="secondary">Reschedule</Button>
                      <Button onClick={() => void cancel(appointment)} size="small" type="button" variant="danger">Cancel</Button>
                    </>
                  ) : <span>{appointment.cancellation_reason ?? '—'}</span>}
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </>
  )
}

export function ReceptionPlaceholderPage() {
  return <section className="panel placeholder-panel"><div className="empty-state"><h3>This reception workflow is coming in a later phase</h3><p>Patient search and appointment management are available in this phase.</p></div></section>
}
