import { useEffect, useState, type FormEvent } from 'react'
import { Activity, CalendarDays, ClipboardList, FileText, Plus, RefreshCw, Search, UserRound } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { authenticatedApiRequest } from '../lib/api'

type QueueAppointment = {
  id: string
  patient_code: string
  patient_name: string
  starts_at: string
  reason: string
  status: string
  appointment_status: 'confirmed' | 'cancelled' | 'rescheduled' | null
  visit_status: 'awaiting_check_in' | null
}

type QueueVisit = {
  id: string
  visit_code: string
  token_no: number
  patient_code: string
  patient_name: string
  allergies: string
  conditions: string
  appointment_time: string | null
  status: string
  visit_status: 'waiting' | 'in_progress' | 'completed'
}

type DisplayQueueAppointment = QueueAppointment & {
  appointment_status: 'confirmed' | 'cancelled' | 'rescheduled'
}
type DoctorQueue = {
  date: string
  appointments: QueueAppointment[]
  visits: QueueVisit[]
  completed_visits: QueueVisit[]
}
type DoctorCatalog = {
  medicines: { id: string; name: string; manufacturer: string; unit: string }[]
  lab_tests: { id: string; name: string; code: string; price_paise: number }[]
}
type Consultation = {
  symptoms: string
  observations: string
  assessment: string
  diagnosis: string
  notes: string
  completed_at: string | null
  follow_up_date: string | null
}
type PrescriptionItem = {
  id: string
  medicine_id: string
  medicine_name: string
  dosage: string
  frequency: string
  duration: string
  quantity: number
  instructions: string
  status: string
}
type DoctorVisit = {
  id: string
  visit_code: string
  status: string
  follow_up_date: string | null
  is_locked: boolean
  consultation: Consultation | null
  prescription_items: PrescriptionItem[]
  lab_orders: { id: string; lab_test_id: string; name: string; code: string; price_paise: number; status: string }[]
}
type PatientRecord = {
  patient: {
    id: string
    patient_code: string
    full_name: string
    dob: string | null
    gender: string | null
    allergies: string
    conditions: string
  }
  history: { id: string; visit_code: string; visit_date: string; token_no: number; status: string; follow_up_date: string | null; diagnosis: string; prescriptions: string[] }[]
  reports: { report_id: string; visit_code: string; uploaded_at: string; test_names: string[] }[]
  visit: DoctorVisit | null
}
type MedicationDraft = {
  medicine_id: string
  dosage: string
  frequency: string
  duration: string
  quantity: string
  instructions: string
}

const emptyConsultation: Consultation = {
  symptoms: '',
  observations: '',
  assessment: '',
  diagnosis: '',
  notes: '',
  completed_at: null,
  follow_up_date: null,
}

function formatTime(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(value))
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(`${value}T00:00:00+05:30`))
}

function statusLabel(status: string) {
  return status.replaceAll('_', ' ')
}

const appointmentStatusLabels: Record<DisplayQueueAppointment['appointment_status'], string> = {
  confirmed: 'Confirmed',
  cancelled: 'Cancelled',
  rescheduled: 'Rescheduled',
}

const visitStatusLabels: Record<QueueVisit['visit_status'] | 'awaiting_check_in', string> = {
  awaiting_check_in: 'Awaiting Check-in',
  waiting: 'Waiting',
  in_progress: 'In Progress',
  completed: 'Completed',
}

export function DoctorQueuePage() {
  const [queue, setQueue] = useState<DoctorQueue | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  async function load() {
    setLoading(true)
    setError('')
    try {
      setQueue(await authenticatedApiRequest<DoctorQueue>('/doctor/queue'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load the doctor queue.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void load() }, [])
  const displayAppointments = queue?.appointments.filter(
    (appointment): appointment is DisplayQueueAppointment => appointment.appointment_status !== null,
  ) ?? []
  const awaitingCheckIn = queue?.appointments.filter((appointment) => appointment.visit_status === 'awaiting_check_in') ?? []
  const waitingVisits = queue?.visits.filter((visit) => visit.visit_status === 'waiting') ?? []
  const inProgressVisits = queue?.visits.filter((visit) => visit.visit_status === 'in_progress') ?? []
  const activeVisits = queue?.visits.filter((visit) => visit.visit_status !== 'completed') ?? []
  const completedVisits = queue?.completed_visits ?? []

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">DOCTOR WORKSPACE</p><h1>Today’s queue</h1><p className="page-heading__subtitle">Appointments and checked-in visits assigned to you.</p></div>
        <Button onClick={() => void load()} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading today’s queue…</p> : null}
      {queue ? (
        <div className="metrics-strip doctor-metrics">
          <div className="metric"><span className="metric__label">Awaiting check-in</span><strong className="metric__value">{awaitingCheckIn.length}</strong><span className="metric__delta">Confirmed or rescheduled</span></div>
          <div className="metric"><span className="metric__label">Waiting</span><strong className="metric__value">{waitingVisits.length}</strong><span className="metric__delta">Checked in for doctor</span></div>
          <div className="metric"><span className="metric__label">In progress</span><strong className="metric__value">{inProgressVisits.length}</strong><span className="metric__delta">Consultations started</span></div>
          <div className="metric"><span className="metric__label">Completed</span><strong className="metric__value">{completedVisits.length}</strong><span className="metric__delta">Consultations today</span></div>
        </div>
      ) : null}
      {queue && activeVisits.length > 0 ? (
        <section className="panel doctor-queue-panel">
          <div className="panel__header"><div><h2>Visit queue</h2><p className="panel__subheading">Checked-in patients waiting for or currently in consultation.</p></div></div>
          <div className="doctor-queue-list">
            {activeVisits.map((visit) => (
              <article className="doctor-queue-row" key={visit.id}>
                <div className="doctor-queue-row__token"><strong>#{visit.token_no}</strong><span>Visit ID: {visit.visit_code}</span></div>
                <div className="doctor-queue-row__patient">
                  <strong>{visit.patient_name}</strong>
                  <span>Patient ID: {visit.patient_code}{visit.appointment_time ? ` · ${formatTime(visit.appointment_time)}` : ' · Walk-in'}</span>
                  {visit.allergies ? <span className="doctor-alert-note"><strong>Allergies:</strong> {visit.allergies}</span> : null}
                  {visit.conditions ? <span><strong>Conditions:</strong> {visit.conditions}</span> : null}
                </div>
                <span className={`appointment-status appointment-status--${visit.visit_status}`}>Visit: {visitStatusLabels[visit.visit_status]}</span>
                <Link className="button button--secondary button--small" to={`/doctor/patients/${encodeURIComponent(visit.patient_code)}?visitId=${encodeURIComponent(visit.id)}`}>Open record</Link>
              </article>
            ))}
          </div>
        </section>
      ) : null}
      {queue && activeVisits.length === 0 ? (
        <section className="panel"><EmptyState description="Checked-in patients waiting for a consultation will appear here." title="No active visits" /></section>
      ) : null}
      {queue && displayAppointments.length > 0 ? (
        <section className="panel doctor-appointments">
          <div className="panel__header"><div><h2>Today’s appointments</h2><p className="panel__subheading">Appointment status is separate from visit status.</p></div></div>
          <div className="doctor-appointment-list">
            {displayAppointments.map((appointment) => (
              <div className="doctor-appointment-row" key={appointment.id}>
                <div><strong>{appointment.patient_name}</strong><span>Patient ID: {appointment.patient_code} · {appointment.reason || 'General consultation'}</span></div>
                <span>{formatTime(appointment.starts_at)}</span>
                <div className="doctor-appointment-row__statuses">
                  <span className={`appointment-status appointment-status--${appointment.appointment_status}`}>Appointment: {appointmentStatusLabels[appointment.appointment_status]}</span>
                  {appointment.visit_status ? <span className={`appointment-status appointment-status--${appointment.visit_status}`}>Visit: {visitStatusLabels[appointment.visit_status]}</span> : null}
                </div>
                <Link to={`/doctor/patients/${encodeURIComponent(appointment.patient_code)}`}>Patient record</Link>
              </div>
            ))}
          </div>
        </section>
      ) : null}
      {queue && completedVisits.length > 0 ? (
        <section className="panel doctor-completed-panel">
          <div className="panel__header"><div><h2>Completed today</h2><p className="panel__subheading">Completed consultations remain visible separately from active visits.</p></div></div>
          <div className="doctor-completed-list">
            {completedVisits.map((visit) => (
              <article className="doctor-completed-card" key={visit.id}>
                <div className="doctor-completed-card__details">
                  <strong>{visit.patient_name}</strong>
                  <span>Patient ID: {visit.patient_code}</span>
                  <span>Visit ID: {visit.visit_code}</span>
                  <span>Token #{visit.token_no}</span>
                </div>
                <div className="doctor-completed-card__actions">
                  <span>{visit.appointment_time ? formatTime(visit.appointment_time) : 'Walk-in'}</span>
                  <span className="appointment-status appointment-status--completed">Visit: Completed</span>
                  <Link className="button button--secondary button--small" to={`/doctor/patients/${encodeURIComponent(visit.patient_code)}?visitId=${encodeURIComponent(visit.id)}`}>View visit</Link>
                </div>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </>
  )
}

export function DoctorPatientSearchPage() {
  const [patientCode, setPatientCode] = useState('')
  const [error, setError] = useState('')
  const navigate = useNavigate()

  function searchPatient(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const code = patientCode.trim().toUpperCase()
    if (!code) {
      setError('Enter a Patient ID to search.')
      return
    }
    setError('')
    navigate(`/doctor/patients/${encodeURIComponent(code)}`)
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">DOCTOR WORKSPACE</p><h1>Patient records</h1><p className="page-heading__subtitle">Search by Patient ID to review records available to your doctor account.</p></div>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <form className="panel doctor-patient-search" onSubmit={(event) => void searchPatient(event)}>
        <Input label="Patient ID" name="patient_code" onChange={(event) => setPatientCode(event.target.value)} placeholder="SC-YYYY-00000" value={patientCode} />
        <Button type="submit"><Search aria-hidden="true" size={15} /> Find patient</Button>
      </form>
      <p className="doctor-access-note">Access is limited to patients who have a visit assigned to your doctor account.</p>
    </>
  )
}

export function DoctorPatientRecordPage() {
  const { patientCode = '' } = useParams()
  const [searchParams] = useSearchParams()
  const visitId = searchParams.get('visitId')
  const [record, setRecord] = useState<PatientRecord | null>(null)
  const [catalog, setCatalog] = useState<DoctorCatalog | null>(null)
  const [consultation, setConsultation] = useState<Consultation>(emptyConsultation)
  const [medications, setMedications] = useState<MedicationDraft[]>([])
  const [selectedTests, setSelectedTests] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const orderedTestIds = new Set(record?.visit?.lab_orders.map((order) => order.lab_test_id) ?? [])

  async function loadRecord() {
    if (!patientCode) return
    setLoading(true)
    setError('')
    setRecord(null)
    setCatalog(null)
    try {
      const suffix = visitId ? `?visit_id=${encodeURIComponent(visitId)}` : ''
      const [patientRecord, doctorCatalog] = await Promise.all([
        authenticatedApiRequest<PatientRecord>(`/doctor/patients/${encodeURIComponent(patientCode)}${suffix}`),
        authenticatedApiRequest<DoctorCatalog>('/doctor/catalog'),
      ])
      setRecord(patientRecord)
      setCatalog(doctorCatalog)
      const workspace = patientRecord.visit
      setConsultation({
        ...emptyConsultation,
        ...workspace?.consultation,
        follow_up_date: workspace?.follow_up_date ?? null,
      })
      setMedications((workspace?.prescription_items ?? [])
        .filter((item) => item.status === 'pending')
        .map((item) => ({
          medicine_id: item.medicine_id,
          dosage: item.dosage,
          frequency: item.frequency,
          duration: item.duration,
          quantity: String(item.quantity),
          instructions: item.instructions,
        })))
      setSelectedTests([])
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load this patient record.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void loadRecord() }, [patientCode, visitId])

  function updateWorkspace(workspace: DoctorVisit) {
    setRecord((current) => current ? { ...current, visit: workspace } : current)
    setConsultation({
      ...emptyConsultation,
      ...workspace.consultation,
      follow_up_date: workspace.follow_up_date,
    })
    setMedications(workspace.prescription_items
      .filter((item) => item.status === 'pending')
      .map((item) => ({
        medicine_id: item.medicine_id,
        dosage: item.dosage,
        frequency: item.frequency,
        duration: item.duration,
        quantity: String(item.quantity),
        instructions: item.instructions,
      })))
    setSuccess('Changes saved.')
  }

  async function startVisit() {
    if (!record?.visit) return
    setSaving('start')
    setError('')
    setSuccess('')
    try {
      const workspace = await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/start`, { method: 'POST' })
      updateWorkspace(workspace)
      setSuccess('Visit started. You can now record the consultation.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not start this visit.')
    } finally {
      setSaving('')
    }
  }

  async function saveConsultation() {
    if (!record?.visit) return
    setSaving('consultation')
    setError('')
    setSuccess('')
    try {
      const workspace = await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/consultation`, {
        method: 'PUT',
        body: {
          symptoms: consultation.symptoms,
          observations: consultation.observations,
          assessment: consultation.assessment,
          diagnosis: consultation.diagnosis,
          notes: consultation.notes,
          follow_up_date: consultation.follow_up_date,
        },
      })
      updateWorkspace(workspace)
      setSuccess('Consultation notes saved.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save consultation notes.')
    } finally {
      setSaving('')
    }
  }

  async function savePrescription() {
    if (!record?.visit) return
    const hasIncompleteMedication = medications.some((item) =>
      !item.medicine_id ||
      !item.dosage.trim() ||
      !item.frequency.trim() ||
      !item.duration.trim() ||
      !Number.isInteger(Number(item.quantity)) ||
      Number(item.quantity) <= 0,
    )
    if (hasIncompleteMedication) {
      setError('Complete the dosage, frequency, duration, and quantity for each medicine before saving.')
      setSuccess('')
      return
    }
    setSaving('prescription')
    setError('')
    setSuccess('')
    try {
      const workspace = await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/prescription`, {
        method: 'PUT',
        body: {
          items: medications.map((item) => ({ ...item, quantity: Number(item.quantity) })),
        },
      })
      updateWorkspace(workspace)
      setSuccess('Prescription saved and approved.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not save the prescription.')
    } finally {
      setSaving('')
    }
  }

  async function orderLabTests() {
    if (!record?.visit || selectedTests.length === 0) return
    setSaving('lab')
    setError('')
    setSuccess('')
    try {
      const workspace = await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/lab-orders`, {
        method: 'POST',
        body: { test_ids: selectedTests },
      })
      updateWorkspace(workspace)
      setSelectedTests([])
      setSuccess('Lab orders sent to the laboratory.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not create lab orders.')
    } finally {
      setSaving('')
    }
  }

  async function completeVisit() {
    if (!record?.visit) return
    setSaving('complete')
    setError('')
    setSuccess('')
    try {
      await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/consultation`, {
        method: 'PUT',
        body: {
          symptoms: consultation.symptoms,
          observations: consultation.observations,
          assessment: consultation.assessment,
          diagnosis: consultation.diagnosis,
          notes: consultation.notes,
          follow_up_date: consultation.follow_up_date,
        },
      })
      const workspace = await authenticatedApiRequest<DoctorVisit>(`/doctor/visits/${encodeURIComponent(record.visit.id)}/complete`, {
        method: 'POST',
        body: { follow_up_date: consultation.follow_up_date || null },
      })
      updateWorkspace(workspace)
      setSuccess(`Consultation completed. Visit status: ${statusLabel(workspace.status)}.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not complete the consultation.')
    } finally {
      setSaving('')
    }
  }

  function updateMedication(index: number, field: keyof MedicationDraft, value: string) {
    setMedications((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, [field]: value } : item))
  }

  if (loading) return <p className="patient-state" aria-live="polite">Loading patient record…</p>
  const currentVisit = record?.visit
  const isVisitStarted = Boolean(record?.visit && record.visit.status !== 'waiting')
  const hasSavedConsultation = Boolean(record?.visit?.consultation)
  const hasClinicalNotes = [consultation.symptoms, consultation.observations, consultation.assessment, consultation.diagnosis, consultation.notes]
    .some((value) => value.trim().length > 0)

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">DOCTOR WORKSPACE / PATIENT RECORD</p><h1>{record?.patient.full_name ?? 'Patient record'}</h1><p className="page-heading__subtitle">{record?.patient.patient_code} · Medical history and current visit.</p></div>
        {record?.visit ? <span className={`appointment-status appointment-status--${record.visit.status}`}>{statusLabel(record.visit.status)}</span> : null}
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {success ? <p className="auth-alert auth-alert--success" role="status">{success}</p> : null}
      {!record ? (
        <section className="panel"><EmptyState description="The patient may not have a visit assigned to your doctor account." title="Patient record unavailable" /></section>
      ) : (
        <>
          <section aria-label="Patient safety information" className="panel doctor-patient-banner">
            <div className="doctor-patient-banner__identity"><UserRound aria-hidden="true" size={18} /><div><strong>{record.patient.full_name}</strong><span>{record.patient.patient_code}{record.patient.dob ? ` · Born ${formatDate(record.patient.dob)}` : ''}{record.patient.gender ? ` · ${record.patient.gender.replaceAll('_', ' ')}` : ''}</span></div></div>
            <div className={`doctor-clinical-alert${record.patient.allergies ? ' doctor-clinical-alert--allergy' : ''}`}><strong>Allergies</strong><span>{record.patient.allergies || 'None recorded'}</span></div>
            <div className="doctor-clinical-alert"><strong>Conditions</strong><span>{record.patient.conditions || 'None recorded'}</span></div>
          </section>

          <section className="panel doctor-history">
            <div className="panel__header"><div><h2>Visit history</h2><p className="panel__subheading">Previous visits assigned to your doctor account.</p></div><ClipboardList aria-hidden="true" size={16} /></div>
            {record.history.length > 0 ? (
              <div className="doctor-history-list">
                {record.history.map((item) => (
                  <Link className={`doctor-history-row${item.id === record.visit?.id ? ' doctor-history-row--active' : ''}`} key={item.id} to={`/doctor/patients/${encodeURIComponent(record.patient.patient_code)}?visitId=${encodeURIComponent(item.id)}`}>
                    <span><strong>{item.visit_code}</strong><small>Token #{item.token_no} · {formatDate(item.visit_date)}{item.follow_up_date ? ` · Follow-up ${formatDate(item.follow_up_date)}` : ''}</small>{item.diagnosis ? <small>Diagnosis: {item.diagnosis}</small> : null}{item.prescriptions.length > 0 ? <small>Prescribed: {item.prescriptions.join(', ')}</small> : null}</span>
                    <span className={`appointment-status appointment-status--${item.status}`}>{statusLabel(item.status)}</span>
                  </Link>
                ))}
              </div>
            ) : <p className="patient-state">No earlier visits are available.</p>}
          </section>

          {record.reports.length > 0 ? (
            <section className="panel doctor-history">
              <div className="panel__header"><div><h2>Laboratory reports</h2><p className="panel__subheading">Uploaded report summaries linked to this patient’s visits.</p></div><FileText aria-hidden="true" size={16} /></div>
              <div className="doctor-report-list">
                {record.reports.map((report) => <div className="doctor-report-row" key={report.report_id}><strong>{report.test_names.join(', ') || 'Lab report'}</strong><span>{report.visit_code} · Uploaded {formatTime(report.uploaded_at)}</span></div>)}
              </div>
            </section>
          ) : null}

          {currentVisit ? (
            <section className="panel doctor-workspace">
              <div className="panel__header">
                  <div><p className="eyebrow">CURRENT VISIT</p><h2>{currentVisit.visit_code}</h2><p className="panel__subheading">Record consultation, medication and laboratory orders for this visit.</p></div>
                  {currentVisit.status === 'waiting' ? <Button disabled={saving !== ''} onClick={() => void startVisit()} type="button">{saving === 'start' ? 'Starting…' : 'Start consultation'}</Button> : null}
              </div>
                {currentVisit.is_locked ? <p className="doctor-access-note">This visit has been invoiced or closed. Its clinical record is read-only.</p> : null}
              <div className="doctor-section">
                <div className="doctor-section__heading"><Activity aria-hidden="true" size={15} /><h3>Consultation notes</h3></div>
                <div className="doctor-notes-grid">
                    <label className="doctor-textarea"><span>Symptoms</span><textarea disabled={!isVisitStarted || currentVisit.is_locked} onChange={(event) => setConsultation((current) => ({ ...current, symptoms: event.target.value }))} value={consultation.symptoms} /></label>
                    <label className="doctor-textarea"><span>Observations</span><textarea disabled={!isVisitStarted || currentVisit.is_locked} onChange={(event) => setConsultation((current) => ({ ...current, observations: event.target.value }))} value={consultation.observations} /></label>
                    <label className="doctor-textarea"><span>Clinical assessment</span><textarea disabled={!isVisitStarted || currentVisit.is_locked} onChange={(event) => setConsultation((current) => ({ ...current, assessment: event.target.value }))} value={consultation.assessment} /></label>
                    <label className="doctor-textarea"><span>Diagnosis</span><textarea disabled={!isVisitStarted || currentVisit.is_locked} onChange={(event) => setConsultation((current) => ({ ...current, diagnosis: event.target.value }))} value={consultation.diagnosis} /></label>
                    <label className="doctor-textarea doctor-textarea--wide"><span>Clinical notes</span><textarea disabled={!isVisitStarted || currentVisit.is_locked} onChange={(event) => setConsultation((current) => ({ ...current, notes: event.target.value }))} value={consultation.notes} /></label>
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Follow-up date (optional)" name="follow_up_date" onChange={(event) => setConsultation((current) => ({ ...current, follow_up_date: event.target.value || null }))} type="date" value={consultation.follow_up_date ?? ''} />
                </div>
                <div className="reception-form__actions">
                    <Button disabled={saving !== '' || currentVisit.is_locked || !isVisitStarted} onClick={() => void saveConsultation()} type="button" variant="secondary">{saving === 'consultation' ? 'Saving…' : 'Save notes'}</Button>
                </div>
              </div>

              <div className="doctor-section">
                <div className="doctor-section__heading"><Plus aria-hidden="true" size={15} /><h3>Prescription</h3><span>Visible allergy warning above applies while prescribing.</span></div>
                {currentVisit.prescription_items.filter((item) => item.status !== 'pending').map((item) => (
                  <div className="doctor-existing-order" key={item.id}><strong>{item.medicine_name}</strong><span>{item.dosage} · {item.frequency} · {item.duration} · Qty {item.quantity} · {statusLabel(item.status)}</span></div>
                ))}
                {medications.map((item, index) => (
                  <div className="doctor-medication-row" key={`${currentVisit.id}-${index}`}>
                    <Select disabled={!isVisitStarted || currentVisit.is_locked} label="Medicine" name={`medicine-${index}`} onChange={(event) => updateMedication(index, 'medicine_id', event.target.value)} options={(catalog?.medicines ?? []).map((medicine) => ({ value: medicine.id, label: `${medicine.name}${medicine.manufacturer ? ` · ${medicine.manufacturer}` : ''}` }))} value={item.medicine_id} />
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Dosage" name={`dosage-${index}`} onChange={(event) => updateMedication(index, 'dosage', event.target.value)} required value={item.dosage} />
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Frequency" name={`frequency-${index}`} onChange={(event) => updateMedication(index, 'frequency', event.target.value)} required value={item.frequency} />
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Duration" name={`duration-${index}`} onChange={(event) => updateMedication(index, 'duration', event.target.value)} required value={item.duration} />
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Quantity" min="1" name={`quantity-${index}`} onChange={(event) => updateMedication(index, 'quantity', event.target.value)} required type="number" value={item.quantity} />
                    <Input disabled={!isVisitStarted || currentVisit.is_locked} label="Instructions" name={`instructions-${index}`} onChange={(event) => updateMedication(index, 'instructions', event.target.value)} value={item.instructions} />
                    <Button disabled={currentVisit.is_locked || !isVisitStarted} onClick={() => setMedications((current) => current.filter((_, itemIndex) => itemIndex !== index))} size="small" type="button" variant="danger">Remove</Button>
                  </div>
                ))}
                <div className="reception-form__actions">
                  <Button disabled={saving !== '' || currentVisit.is_locked || !isVisitStarted || !catalog?.medicines.length} onClick={() => setMedications((current) => [...current, { medicine_id: catalog?.medicines[0]?.id ?? '', dosage: '', frequency: '', duration: '', quantity: '1', instructions: '' }])} type="button" variant="secondary">Add medicine</Button>
                  <Button disabled={saving !== '' || currentVisit.is_locked || !isVisitStarted || !hasSavedConsultation} onClick={() => void savePrescription()} type="button">{saving === 'prescription' ? 'Saving…' : 'Save prescription'}</Button>
                </div>
              </div>

              <div className="doctor-section">
                <div className="doctor-section__heading"><FileText aria-hidden="true" size={15} /><h3>Laboratory orders</h3></div>
                {currentVisit.lab_orders.map((order) => <div className="doctor-existing-order" key={order.id}><strong>{order.name}</strong><span>{order.code} · ₹{(order.price_paise / 100).toFixed(2)} · {statusLabel(order.status)}</span></div>)}
                <div className="doctor-lab-picker">
                  {(catalog?.lab_tests ?? []).filter((test) => !orderedTestIds.has(test.id)).map((test) => (
                    <label className="doctor-order-option" key={test.id}>
                      <input checked={selectedTests.includes(test.id)} disabled={!isVisitStarted || currentVisit.is_locked || !hasSavedConsultation} onChange={(event) => setSelectedTests((current) => event.target.checked ? [...current, test.id] : current.filter((id) => id !== test.id))} type="checkbox" />
                      <span><strong>{test.name}</strong><small>{test.code} · ₹{(test.price_paise / 100).toFixed(2)}</small></span>
                    </label>
                  ))}
                </div>
                <div className="reception-form__actions"><Button disabled={saving !== '' || currentVisit.is_locked || !isVisitStarted || !hasSavedConsultation || selectedTests.length === 0} onClick={() => void orderLabTests()} type="button">{saving === 'lab' ? 'Ordering…' : 'Send lab orders'}</Button></div>
              </div>
              <div className="reception-form__actions">
                {!currentVisit.consultation?.completed_at ? (
                  <Button disabled={saving !== '' || currentVisit.is_locked || !isVisitStarted || !hasClinicalNotes} onClick={() => void completeVisit()} type="button">{saving === 'complete' ? 'Ending consultation…' : 'End consultation'}</Button>
                ) : (
                  <Link className="button" to="/doctor">Next patient</Link>
                )}
              </div>
            </section>
          ) : <section className="panel"><EmptyState description="Open a visit from the queue to view or update this patient’s current consultation." title="No current visit selected" /></section>}

          <Link className="doctor-back-link" to="/doctor/patients"><CalendarDays aria-hidden="true" size={14} /> Search another patient</Link>
        </>
      )}
    </>
  )
}
