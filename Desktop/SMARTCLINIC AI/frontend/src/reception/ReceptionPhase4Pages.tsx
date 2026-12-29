import { useEffect, useState, type FormEvent } from 'react'
import { Activity, CalendarDays, Clock3, RefreshCw, Settings2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { authenticatedApiRequest } from '../lib/api'

type Dashboard = {
  date: string
  appointments: number
  checked_in: number
  waiting: number
  pending_bills: number
}

type QueueEntry = {
  id: string
  visit_code: string
  token_no: number
  visit_date: string
  patient_id: string
  patient_code: string
  patient_name: string
  doctor_id: string
  doctor_name: string
  appointment_id: string | null
  appointment_time: string | null
  status: string
  created_at: string
}

type Schedule = {
  id: string
  weekday: number
  start_time: string
  end_time: string
  slot_minutes: number
  max_patients_per_slot: number
}

type Doctor = {
  id: string
  full_name: string
  speciality: string
  consultation_fee_paise: number
  schedules: Schedule[]
}

type LabTest = {
  id: string
  name: string
  code: string
  price_paise: number
  is_active: boolean
}

type ClinicSettings = { doctors: Doctor[]; lab_tests: LabTest[] }

const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

function formatTime(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(value))
}

function formatPaise(value: number) {
  return (value / 100).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export function ReceptionDashboardPage() {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  async function load(showLoading = true) {
    if (showLoading) {
      setLoading(true)
      setError('')
    }
    try {
      setDashboard(await authenticatedApiRequest<Dashboard>('/reception/dashboard'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load the reception dashboard.')
    } finally {
      if (showLoading) setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    const refreshTimer = window.setInterval(() => { void load(false) }, 10_000)
    return () => window.clearInterval(refreshTimer)
  }, [])

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Overview</h1><p className="page-heading__subtitle">Today’s appointments and patient flow.</p></div>
        <Button onClick={() => void load()} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading today’s activity…</p> : null}
      {!loading && dashboard ? (
        <>
          <div className="metrics-strip reception-metrics">
            <Link className="metric metric--link" to="/reception/appointments"><span className="metric__label">Appointments</span><strong className="metric__value">{dashboard.appointments}</strong><span className="metric__delta">Today’s schedule</span></Link>
            <Link className="metric metric--link" to="/reception/queue"><span className="metric__label">Checked in</span><strong className="metric__value">{dashboard.checked_in}</strong><span className="metric__delta">Active visits</span></Link>
            <Link className="metric metric--link" to="/reception/queue"><span className="metric__label">Waiting</span><strong className="metric__value">{dashboard.waiting}</strong><span className="metric__delta">In the queue</span></Link>
            <Link className="metric metric--link" to="/reception/billing"><span className="metric__label">Pending bills</span><strong className="metric__value">{dashboard.pending_bills}</strong><span className="metric__delta">Awaiting payment</span></Link>
          </div>
          <section className="panel reception-next-actions">
            <div className="panel__header"><div><h2>Reception desk</h2><p className="panel__subheading">Continue today’s patient workflow.</p></div></div>
            <div className="reception-action-links">
              <Link to="/reception/appointments"><CalendarDays aria-hidden="true" size={16} /><span><strong>Manage appointments</strong><small>Check in scheduled patients</small></span></Link>
              <Link to="/reception/queue"><Activity aria-hidden="true" size={16} /><span><strong>Open live queue</strong><small>View checked-in visits and tokens</small></span></Link>
              <Link to="/reception/patients"><Settings2 aria-hidden="true" size={16} /><span><strong>Find a patient</strong><small>Search records or register a walk-in</small></span></Link>
            </div>
          </section>
        </>
      ) : null}
    </>
  )
}

export function ReceptionQueuePage() {
  const [queue, setQueue] = useState<QueueEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [lastUpdated, setLastUpdated] = useState('')

  async function load() {
    try {
      const entries = await authenticatedApiRequest<QueueEntry[]>('/reception/queue')
      setQueue(entries)
      setError('')
      setLastUpdated(new Date().toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata' }))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not refresh the live queue.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => { void load() }, 10_000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Live queue</h1><p className="page-heading__subtitle">Visits refresh automatically every 10 seconds.</p></div>
        <Button onClick={() => void load()} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh now</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error} Queue refresh will retry automatically.</p> : null}
      {lastUpdated ? <p className="queue-updated"><Clock3 aria-hidden="true" size={13} /> Updated {lastUpdated}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading today’s queue…</p> : null}
      {!loading && !error && queue.length === 0 ? (
        <section className="panel"><EmptyState description="Check in an appointment or a walk-in patient to add the first visit." title="The queue is empty" /></section>
      ) : null}
      {!loading && queue.length > 0 ? (
        <section aria-label="Live patient queue" className="panel reception-table-panel">
          <div className="reception-table reception-table--queue">
            <div className="reception-table__head"><span>Token / Visit</span><span>Patient</span><span>Doctor</span><span>Appointment</span><span>Status</span></div>
            {queue.map((visit) => (
              <article className="reception-table__row" key={visit.id}>
                <div><strong>#{visit.token_no}</strong><span>{visit.visit_code}</span></div>
                <div><strong>{visit.patient_name}</strong><span>{visit.patient_code}</span></div>
                <div><strong>{visit.doctor_name}</strong></div>
                <span>{visit.appointment_time ? formatTime(visit.appointment_time) : 'Walk-in'}</span>
                <span className={`appointment-status appointment-status--${visit.status}`}>{visit.status.replaceAll('_', ' ')}</span>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </>
  )
}

export function ReceptionSettingsPage() {
  const [settings, setSettings] = useState<ClinicSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [savingKey, setSavingKey] = useState('')
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const [feeValues, setFeeValues] = useState<Record<string, string>>({})
  const [priceValues, setPriceValues] = useState<Record<string, string>>({})
  const [scheduleId, setScheduleId] = useState('')
  const [scheduleDoctorId, setScheduleDoctorId] = useState('')
  const [weekday, setWeekday] = useState('0')
  const [startTime, setStartTime] = useState('09:00')
  const [endTime, setEndTime] = useState('17:00')
  const [slotMinutes, setSlotMinutes] = useState('30')
  const [maxPatientsPerSlot, setMaxPatientsPerSlot] = useState('1')

  async function load() {
    setLoading(true)
    setError('')
    try {
      const result = await authenticatedApiRequest<ClinicSettings>('/reception/settings')
      setSettings(result)
      setFeeValues(Object.fromEntries(result.doctors.map((doctor) => [doctor.id, (doctor.consultation_fee_paise / 100).toFixed(2)])))
      setPriceValues(Object.fromEntries(result.lab_tests.map((test) => [test.id, (test.price_paise / 100).toFixed(2)])))
      setScheduleDoctorId((current) => current || result.doctors[0]?.id || '')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load clinic settings.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [])

  async function saveDoctorFee(doctor: Doctor) {
    const fee = Number(feeValues[doctor.id])
    if (!Number.isFinite(fee) || fee < 0) {
      setError('Enter a valid non-negative consultation fee.')
      return
    }
    setSavingKey(`doctor-${doctor.id}`)
    setError('')
    setSaved('')
    try {
      await authenticatedApiRequest(`/reception/settings/doctors/${encodeURIComponent(doctor.id)}/fee`, {
        method: 'POST',
        body: { consultation_fee_paise: Math.round(fee * 100) },
      })
      setSaved(`Consultation fee saved for ${doctor.full_name}.`)
      await load()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save the consultation fee.')
    } finally {
      setSavingKey('')
    }
  }

  async function saveLabPrice(test: LabTest) {
    const price = Number(priceValues[test.id])
    if (!Number.isFinite(price) || price < 0) {
      setError('Enter a valid non-negative lab test price.')
      return
    }
    setSavingKey(`test-${test.id}`)
    setError('')
    setSaved('')
    try {
      await authenticatedApiRequest(`/reception/settings/lab-tests/${encodeURIComponent(test.id)}/price`, {
        method: 'POST',
        body: { price_paise: Math.round(price * 100) },
      })
      setSaved(`${test.name} price saved.`)
      await load()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save the lab test price.')
    } finally {
      setSavingKey('')
    }
  }

  function editSchedule(doctor: Doctor, schedule: Schedule) {
    setScheduleId(schedule.id)
    setScheduleDoctorId(doctor.id)
    setWeekday(String(schedule.weekday))
    setStartTime(schedule.start_time.slice(0, 5))
    setEndTime(schedule.end_time.slice(0, 5))
    setSlotMinutes(String(schedule.slot_minutes))
    setMaxPatientsPerSlot(String(schedule.max_patients_per_slot))
    setError('')
    setSaved('')
  }

  async function saveSchedule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSavingKey('schedule')
    setError('')
    setSaved('')
    try {
      await authenticatedApiRequest(
        scheduleId ? `/reception/settings/schedules/${encodeURIComponent(scheduleId)}` : '/reception/settings/schedules',
        {
          method: 'POST',
          body: {
            doctor_id: scheduleDoctorId,
            weekday: Number(weekday),
            start_time: startTime,
            end_time: endTime,
            slot_minutes: Number(slotMinutes),
            max_patients_per_slot: Number(maxPatientsPerSlot),
          },
        },
      )
      setSaved(scheduleId ? 'Doctor schedule updated.' : 'Doctor schedule added.')
      setScheduleId('')
      await load()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save the doctor schedule.')
    } finally {
      setSavingKey('')
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Clinic settings</h1><p className="page-heading__subtitle">Manage doctor availability and service prices.</p></div>
        <Button onClick={() => void load()} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {saved ? <p className="auth-alert auth-alert--success" role="status">{saved}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading clinic settings…</p> : null}
      {settings ? (
        <>
          <section className="panel settings-panel">
            <div className="panel__header"><div><h2>Doctors and consultation fees</h2><p className="panel__subheading">Fees are entered in rupees and stored in paise.</p></div></div>
            {settings.doctors.map((doctor) => (
              <div className="settings-doctor-row" key={doctor.id}>
                <div className="settings-doctor-row__identity"><strong>{doctor.full_name}</strong><span>{doctor.speciality}</span></div>
                <Input
                  label="Consultation fee (₹)"
                  min="0"
                  name={`fee-${doctor.id}`}
                  onChange={(event) => setFeeValues((current) => ({ ...current, [doctor.id]: event.target.value }))}
                  step="0.01"
                  type="number"
                  value={feeValues[doctor.id] ?? formatPaise(doctor.consultation_fee_paise)}
                />
                <Button disabled={savingKey === `doctor-${doctor.id}`} onClick={() => void saveDoctorFee(doctor)} size="small" type="button" variant="secondary">Save fee</Button>
              </div>
            ))}
            {settings.doctors.length === 0 ? <p className="patient-state">No active doctors found.</p> : null}
          </section>

          <section className="panel settings-panel">
            <div className="panel__header"><div><h2>Doctor schedules</h2><p className="panel__subheading">Available booking slots follow these weekly schedules.</p></div></div>
            <div className="settings-schedule-list">
              {settings.doctors.flatMap((doctor) => doctor.schedules.map((schedule) => (
                <div className="settings-schedule-row" key={schedule.id}>
                  <div><strong>{doctor.full_name}</strong><span>{weekdays[schedule.weekday]} · {schedule.start_time.slice(0, 5)}–{schedule.end_time.slice(0, 5)} · {schedule.slot_minutes} min slots · up to {schedule.max_patients_per_slot} patients per slot</span></div>
                  <Button onClick={() => editSchedule(doctor, schedule)} size="small" type="button" variant="secondary">Edit</Button>
                </div>
              )))}
              {settings.doctors.every((doctor) => doctor.schedules.length === 0) ? <p className="patient-state">No weekly schedules have been configured.</p> : null}
            </div>
            <form className="reception-form__schedule" onSubmit={(event) => void saveSchedule(event)}>
              <h3>{scheduleId ? 'Edit schedule' : 'Add a weekly schedule'}</h3>
              <div className="reception-form__fields">
                <Select label="Doctor" name="schedule_doctor" onChange={(event) => setScheduleDoctorId(event.target.value)} options={settings.doctors.map((doctor) => ({ value: doctor.id, label: doctor.full_name }))} value={scheduleDoctorId} />
                <Select label="Weekday" name="weekday" onChange={(event) => setWeekday(event.target.value)} options={weekdays.map((label, value) => ({ value: String(value), label }))} value={weekday} />
                <Input label="Start time" name="start_time" onChange={(event) => setStartTime(event.target.value)} required type="time" value={startTime} />
                <Input label="End time" name="end_time" onChange={(event) => setEndTime(event.target.value)} required type="time" value={endTime} />
                <Input label="Slot length (minutes)" min="5" max="240" name="slot_minutes" onChange={(event) => setSlotMinutes(event.target.value)} required type="number" value={slotMinutes} />
                <Input label="Maximum patients per slot" min="1" name="max_patients_per_slot" onChange={(event) => setMaxPatientsPerSlot(event.target.value)} required type="number" value={maxPatientsPerSlot} />
              </div>
              <div className="reception-form__actions">
                {scheduleId ? <Button onClick={() => setScheduleId('')} type="button" variant="secondary">Cancel edit</Button> : null}
                <Button disabled={savingKey === 'schedule' || settings.doctors.length === 0} type="submit">{savingKey === 'schedule' ? 'Saving…' : scheduleId ? 'Save schedule' : 'Add schedule'}</Button>
              </div>
            </form>
          </section>

          <section className="panel settings-panel">
            <div className="panel__header"><div><h2>Laboratory test prices</h2><p className="panel__subheading">Updated prices apply to future test orders.</p></div></div>
            {settings.lab_tests.map((test) => (
              <div className="settings-lab-row" key={test.id}>
                <div><strong>{test.name}</strong><span>{test.code}{test.is_active ? '' : ' · Inactive'}</span></div>
                <Input
                  label="Price (₹)"
                  min="0"
                  name={`price-${test.id}`}
                  onChange={(event) => setPriceValues((current) => ({ ...current, [test.id]: event.target.value }))}
                  step="0.01"
                  type="number"
                  value={priceValues[test.id] ?? formatPaise(test.price_paise)}
                />
                <Button disabled={savingKey === `test-${test.id}`} onClick={() => void saveLabPrice(test)} size="small" type="button" variant="secondary">Save price</Button>
              </div>
            ))}
            {settings.lab_tests.length === 0 ? <p className="patient-state">No lab tests configured.</p> : null}
          </section>
        </>
      ) : null}
    </>
  )
}
