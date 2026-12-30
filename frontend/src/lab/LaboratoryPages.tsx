import { useEffect, useState, type FormEvent } from 'react'
import { ArrowRight, CheckCircle2, FileText, FlaskConical, RefreshCw, ShieldCheck } from 'lucide-react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Input } from '../components/ui/Input'
import { authenticatedApiRequest } from '../lib/api'

type LabOrderStatus = 'ordered' | 'sample_collected' | 'in_progress' | 'completed' | 'declined'
type LabOrder = {
  id: string
  name: string
  code: string
  price_paise: number
  status: LabOrderStatus
  status_reason: string | null
}
type LabReport = {
  id: string
  patient_name: string
  patient_code: string
  visit_code: string
  uploaded_at: string
  test_names: string[]
  status: 'uploaded'
}
type LabVisit = {
  id: string
  visit_code: string
  visit_date: string
  visit_status: string
  patient_code: string
  patient_name: string
  orders: LabOrder[]
  reports: LabReport[]
}
type LabDashboard = {
  new_orders: number
  pending_samples: number
  in_progress: number
  reports_awaiting_upload: number
  completed_today: number
}
type LabWorklistSection = 'ordered' | 'sample_collected' | 'in_progress' | 'reports_to_upload' | 'completed_today'
type LabWorklistItem = {
  id: string
  visit_id: string
  report_id: string | null
  patient_name: string
  patient_code: string
  visit_code: string
  test_names: string[]
  occurred_at: string
  status: 'ordered' | 'sample_collected' | 'in_progress' | 'completed' | 'uploaded'
}
type SignedReportURL = { url: string; expires_in_seconds: number }
type LabChallenge = {
  masked_phone: string
  delivery_channel: 'sms' | 'whatsapp' | 'terminal' | 'patient_portal'
  expires_in_seconds: number
  resend_after_seconds: number
}

const nextOrderStatus: Partial<Record<LabOrderStatus, LabOrderStatus>> = {
  ordered: 'sample_collected',
  sample_collected: 'in_progress',
  in_progress: 'completed',
}

function orderStatusLabel(status: string) {
  return status.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

const worklistSections: Record<LabWorklistSection, { title: string; emptyTitle: string; emptyDescription: string }> = {
  ordered: {
    title: 'New Orders',
    emptyTitle: 'No new orders',
    emptyDescription: 'Newly prescribed laboratory tests will appear here.',
  },
  sample_collected: {
    title: 'Samples Collected',
    emptyTitle: 'No collected samples',
    emptyDescription: 'Tests with collected samples will appear here.',
  },
  in_progress: {
    title: 'In Progress',
    emptyTitle: 'No tests in progress',
    emptyDescription: 'Tests currently being processed will appear here.',
  },
  reports_to_upload: {
    title: 'Reports to Upload',
    emptyTitle: 'No reports awaiting upload',
    emptyDescription: 'Completed tests without an uploaded report will appear here.',
  },
  completed_today: {
    title: 'Completed Today',
    emptyTitle: 'No reports completed today',
    emptyDescription: 'Successfully uploaded reports from today will appear here.',
  },
}

function isLabWorklistSection(value: string | undefined): value is LabWorklistSection {
  return value === 'ordered' ||
    value === 'sample_collected' ||
    value === 'in_progress' ||
    value === 'reports_to_upload' ||
    value === 'completed_today'
}

function formatUploadedAt(value: string) {
  return new Intl.DateTimeFormat('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  }).format(new Date(value))
}

function LabReportCard({ report }: { report: LabReport }) {
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState('')

  async function openReport() {
    setOpening(true)
    setError('')
    try {
      const signed = await authenticatedApiRequest<SignedReportURL>(`/lab/reports/${report.id}/download-url`)
      window.location.assign(signed.url)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not open this report.')
      setOpening(false)
    }
  }

  return (
    <article className="lab-history-row">
      <div className="lab-next-step__icon"><CheckCircle2 aria-hidden="true" size={17} /></div>
      <div className="lab-history-row__details">
        <strong>{report.patient_name}</strong>
        <span>Patient ID: {report.patient_code}</span>
        <span>Visit ID: {report.visit_code}</span>
        <span>Completed tests: {report.test_names.join(', ') || 'No test names recorded'}</span>
        <span>Uploaded: {formatUploadedAt(report.uploaded_at)}</span>
        {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      </div>
      <span className="lab-report-status">{orderStatusLabel(report.status)}</span>
      <Button disabled={opening} onClick={() => void openReport()} size="small" variant="secondary">{opening ? 'Opening…' : 'View Report'}</Button>
    </article>
  )
}

function useLabVisit(initialPatientCode = '', initialVisitId = '') {
  const [patientCode, setPatientCode] = useState(initialPatientCode)
  const [otp, setOtp] = useState('')
  const [challenge, setChallenge] = useState<LabChallenge | null>(null)
  const [visit, setVisit] = useState<LabVisit | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    setPatientCode(initialPatientCode)
    setVisit(null)
    setChallenge(null)
    setOtp('')
    setError('')
    setMessage('')
    if (!initialVisitId) return
    let active = true
    setLoading(true)
    setError('')
    void authenticatedApiRequest<LabVisit>(`/lab/visits/${initialVisitId}`)
      .then((result) => {
        if (active) {
          setVisit(result)
          setMessage('Opened an existing lab visit. New orders still require patient verification.')
        }
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not open this lab visit.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [initialPatientCode, initialVisitId])

  async function requestCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setLoading(true)
    setError('')
    setMessage('')
    try {
      const result = await authenticatedApiRequest<LabChallenge>('/verification/request', {
        method: 'POST',
        body: { patient_code: patientCode.trim().toUpperCase(), purpose: 'lab' },
      })
      setChallenge(result)
      setMessage(
        result.delivery_channel === 'patient_portal'
          ? 'Verification code is available in the patient portal. Ask the patient to open their dashboard; it expires in five minutes.'
          : result.delivery_channel === 'terminal'
          ? 'Verification code printed in the backend terminal. Enter that code here; it expires in five minutes.'
          : `Verification code sent to ${result.masked_phone} by ${result.delivery_channel === 'sms' ? 'SMS' : 'WhatsApp'}. It expires in five minutes.`,
      )
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not request a verification code.')
    } finally {
      setLoading(false)
    }
  }

  async function verifyCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setLoading(true)
    setError('')
    setMessage('')
    try {
      const grant = await authenticatedApiRequest<{ visit_id: string }>('/verification/confirm', {
        method: 'POST',
        body: { patient_code: patientCode.trim().toUpperCase(), code: otp, purpose: 'lab' },
      })
      const verifiedVisit = await authenticatedApiRequest<LabVisit>(`/lab/visits/${grant.visit_id}`)
      setVisit(verifiedVisit)
      setOtp('')
      setMessage('Patient verified. Visit access is available for 30 minutes.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not verify this patient.')
    } finally {
      setLoading(false)
    }
  }

  async function reloadVisit() {
    if (!visit) return
    const refreshed = await authenticatedApiRequest<LabVisit>(`/lab/visits/${visit.id}`)
    setVisit(refreshed)
  }

  return {
    challenge,
    error,
    loading,
    message,
    otp,
    patientCode,
    reloadVisit,
    requestCode,
    setError,
    setMessage,
    setOtp,
    setPatientCode,
    setVisit,
    verifyCode,
    visit,
  }
}

export function LaboratoryDashboardPage() {
  const [counts, setCounts] = useState<LabDashboard | null>(null)
  const [error, setError] = useState('')
  const [reports, setReports] = useState<LabReport[]>([])
  const [reportsLoading, setReportsLoading] = useState(true)
  const [reportsError, setReportsError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    let active = true
    const load = () => {
      void authenticatedApiRequest<LabDashboard>('/lab/dashboard')
        .then((result) => { if (active) { setCounts(result); setError('') } })
        .catch((requestError: unknown) => {
          if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load the laboratory dashboard.')
        })
      void authenticatedApiRequest<LabReport[]>('/lab/reports')
        .then((result) => { if (active) { setReports(result); setReportsError('') } })
        .catch((requestError: unknown) => {
          if (active) setReportsError(requestError instanceof Error ? requestError.message : 'Could not load recent reports.')
        })
        .finally(() => { if (active) setReportsLoading(false) })
    }
    load()
    const refreshTimer = window.setInterval(load, 30_000)
    return () => {
      active = false
      window.clearInterval(refreshTimer)
    }
  }, [refreshKey])

  const pendingOrderCount = counts
    ? counts.new_orders + counts.pending_samples + counts.in_progress + counts.reports_awaiting_upload
    : null
  const metrics = [
    { label: 'New Orders', value: counts?.new_orders, section: 'ordered' },
    { label: 'Samples Collected', value: counts?.pending_samples, section: 'sample_collected' },
    { label: 'In Progress', value: counts?.in_progress, section: 'in_progress' },
    { label: 'Reports to Upload', value: counts?.reports_awaiting_upload, section: 'reports_to_upload' },
    { label: 'Completed Today', value: counts?.completed_today, section: 'completed_today' },
  ]

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">LABORATORY WORKSPACE</p><h1>Laboratory dashboard</h1><p className="page-heading__subtitle">Track active test orders and publish reports to the patient portal.</p></div>
        <div className="lab-dashboard-actions">
          <Button onClick={() => setRefreshKey((current) => current + 1)} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh</Button>
          <Link className="button button--primary button--medium" to="/lab/verify"><ShieldCheck size={15} /> Verify a patient</Link>
        </div>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <section aria-label="Laboratory workload" className="lab-metrics">
        {metrics.map((metric) => (
          <Link className="panel lab-metric lab-metric--link" key={metric.label} to={`/lab/worklist/${metric.section}`}>
            <span>{metric.label}</span>
            <strong>{metric.value ?? '—'}</strong>
            <span className="lab-metric__action">View records <ArrowRight aria-hidden="true" size={13} /></span>
          </Link>
        ))}
      </section>
      {pendingOrderCount === 0 ? (
        <section className="panel lab-empty-orders">
          <EmptyState description="There are no new orders, samples, tests in progress, or reports awaiting upload." title="No pending lab orders. All caught up!" />
        </section>
      ) : null}
      <section className="panel lab-recent-reports">
        <div className="panel__header">
          <div><h2>Recently Completed Reports</h2><p className="panel__subheading">Reports uploaded successfully for completed tests.</p></div>
          <Link className="lab-history-link" to="/lab/reports">View report history</Link>
        </div>
        {reportsError ? <p className="auth-alert auth-alert--error" role="alert">{reportsError}</p> : null}
        {reportsLoading ? <p className="patient-state" aria-live="polite">Loading completed reports…</p> : null}
        {!reportsLoading && !reportsError && reports.length === 0 ? <EmptyState description="Uploaded laboratory reports will appear here." title="No completed reports yet" /> : null}
        {!reportsLoading && reports.length > 0 ? (
          <div className="lab-history-list">
            {reports.slice(0, 5).map((report) => <LabReportCard key={report.id} report={report} />)}
          </div>
        ) : null}
      </section>
      <section className="panel lab-next-step">
        <div className="lab-next-step__icon"><FlaskConical aria-hidden="true" size={18} /></div>
        <div><h2>Start with patient verification</h2><p>Confirm the patient using their Patient ID and the OTP sent to their registered WhatsApp before viewing visit details.</p></div>
        <Link aria-label="Verify patient" className="icon-button" to="/lab/verify"><ArrowRight size={18} /></Link>
      </section>
    </>
  )
}

export function LaboratoryWorklistPage() {
  const { section } = useParams()
  const [items, setItems] = useState<LabWorklistItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reloadKey, setReloadKey] = useState(0)
  const validSection = isLabWorklistSection(section)
  const sectionDetails = validSection ? worklistSections[section] : null

  useEffect(() => {
    if (!isLabWorklistSection(section)) {
      setError('Choose a valid laboratory worklist.')
      setLoading(false)
      return
    }

    let active = true
    setItems([])
    setLoading(true)
    const load = (showLoading: boolean) => {
      if (showLoading) setLoading(true)
      setError('')
      void authenticatedApiRequest<LabWorklistItem[]>(`/lab/worklist/${section}`)
        .then((result) => { if (active) setItems(result) })
        .catch((requestError: unknown) => {
          if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load this worklist.')
        })
        .finally(() => { if (active && showLoading) setLoading(false) })
    }
    load(true)
    const refreshTimer = window.setInterval(() => load(false), 30_000)
    return () => {
      active = false
      window.clearInterval(refreshTimer)
    }
  }, [section, reloadKey])

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">LABORATORY WORKSPACE</p><h1>{sectionDetails?.title ?? 'Laboratory worklist'}</h1><p className="page-heading__subtitle">Live worklist data refreshes automatically every 30 seconds. New orders require OTP verification; later-stage lab work can be opened directly.</p></div>
        <Button disabled={loading} onClick={() => setReloadKey((current) => current + 1)} variant="secondary"><RefreshCw aria-hidden="true" size={14} /> Refresh</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <section className="panel lab-worklist-panel">
        {loading ? <p className="patient-state" aria-live="polite">Loading worklist…</p> : null}
        {!loading && !error && items.length === 0 && sectionDetails ? (
          <EmptyState description={sectionDetails.emptyDescription} title={sectionDetails.emptyTitle} />
        ) : null}
        {!loading && !error && items.length > 0 ? (
          <div className="lab-worklist-list">
            {items.map((item) => section === 'completed_today' ? (
              <LabReportCard
                key={item.id}
                report={{
                  id: item.report_id ?? item.id,
                  patient_name: item.patient_name,
                  patient_code: item.patient_code,
                  visit_code: item.visit_code,
                  uploaded_at: item.occurred_at,
                  test_names: item.test_names,
                  status: 'uploaded',
                }}
              />
            ) : (
              <article className="lab-worklist-row" key={item.id}>
                <div className="lab-worklist-row__details">
                  <strong>{item.patient_name}</strong>
                  <span>Patient ID: {item.patient_code}</span>
                  <span>Visit ID: {item.visit_code}</span>
                  <span>Tests: {item.test_names.join(', ')}</span>
                  <span>Updated: {formatUploadedAt(item.occurred_at)}</span>
                </div>
                <span className={`lab-worklist-status lab-worklist-status--${item.status}`}>
                  {section === 'reports_to_upload' ? 'Completed · Report pending upload' : orderStatusLabel(item.status)}
                </span>
                <Link
                  className="button button--secondary button--small"
                  to={section === 'ordered'
                    ? `/lab/verify?patientCode=${encodeURIComponent(item.patient_code)}`
                    : `/lab/verify?patientCode=${encodeURIComponent(item.patient_code)}&visitId=${encodeURIComponent(item.visit_id)}`}
                >
                  {section === 'ordered' ? 'Verify & open visit' : 'Open visit'}
                </Link>
              </article>
            ))}
          </div>
        ) : null}
      </section>
    </>
  )
}

export function LaboratoryVerificationPage() {
  const [searchParams] = useSearchParams()
  const {
    challenge,
    error,
    loading,
    message,
    otp,
    patientCode,
    reloadVisit,
    requestCode,
    setError,
    setMessage,
    setOtp,
    setPatientCode,
    setVisit,
    verifyCode,
    visit,
  } = useLabVisit(searchParams.get('patientCode') ?? '', searchParams.get('visitId') ?? '')
  const [savingOrder, setSavingOrder] = useState('')
  const [declineId, setDeclineId] = useState('')
  const [declineReason, setDeclineReason] = useState('')
  const [reportFile, setReportFile] = useState<File | null>(null)
  const [selectedOrders, setSelectedOrders] = useState<string[]>([])
  const [uploading, setUploading] = useState(false)

  async function updateOrder(order: LabOrder, status: LabOrderStatus, statusReason?: string) {
    if (!visit) return
    setSavingOrder(order.id)
    setError('')
    setMessage('')
    try {
      const updated = await authenticatedApiRequest<LabVisit>(`/lab/order-items/${order.id}`, {
        method: 'PATCH',
        body: { status, ...(statusReason ? { status_reason: statusReason } : {}) },
      })
      setVisit(updated)
      setDeclineId('')
      setDeclineReason('')
      setMessage(`${order.name} marked ${orderStatusLabel(status).toLowerCase()}.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not update this test.')
    } finally {
      setSavingOrder('')
    }
  }

  async function uploadReport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!visit || !reportFile || selectedOrders.length === 0) return
    const form = event.currentTarget
    setUploading(true)
    setError('')
    setMessage('')
    const body = new FormData()
    body.append('file', reportFile)
    selectedOrders.forEach((id) => body.append('order_item_ids', id))
    try {
      const result = await authenticatedApiRequest<{ message: string }>(`/lab/visits/${visit.id}/reports`, {
        method: 'POST',
        body,
      })
      await reloadVisit()
      setReportFile(null)
      setSelectedOrders([])
      form.reset()
      setMessage(result.message)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not upload this report.')
    } finally {
      setUploading(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">PATIENT VERIFICATION</p><h1>Verify and process tests</h1><p className="page-heading__subtitle">OTP verification is required for new lab orders. Existing sample, in-progress, and report-upload work can be opened from its worklist.</p></div>
      </div>
      <section className="panel lab-verify-panel">
        {visit ? (
          <p className="lab-privacy-note">This visit is open for its existing lab work. <Link to="/lab">Return to laboratory dashboard</Link>.</p>
        ) : (
          <>
            <form className="lab-verify-form" onSubmit={(event) => void requestCode(event)}>
              <Input autoComplete="off" label="Patient ID" maxLength={14} onChange={(event) => setPatientCode(event.target.value)} placeholder="SC-2026-00124" required value={patientCode} />
              <Button disabled={loading} type="submit">{loading ? 'Sending…' : challenge ? 'Resend code' : 'Send verification code'}</Button>
            </form>
            {challenge ? (
              <form className="lab-verify-form lab-verify-form--otp" onSubmit={(event) => void verifyCode(event)}>
                <Input autoComplete="one-time-code" inputMode="numeric" label="Six-digit verification code" maxLength={6} minLength={6} onChange={(event) => setOtp(event.target.value.replace(/\D/g, '').slice(0, 6))} pattern="[0-9]{6}" required value={otp} />
                <Button disabled={loading || otp.length !== 6} type="submit">{loading ? 'Verifying…' : 'Verify and open visit'}</Button>
              </form>
            ) : null}
          </>
        )}
        {message ? <p className="auth-alert auth-alert--success" role="status">{message}</p> : null}
        {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
        {!visit && challenge ? <p className="lab-privacy-note">The code expires in {Math.ceil(challenge.expires_in_seconds / 60)} minutes. Request a new code after {challenge.resend_after_seconds} seconds if needed.</p> : null}
      </section>
      {visit ? (
        <LabVisitWorkspace
          declineId={declineId}
          declineReason={declineReason}
          requiresVerificationForNewOrders={Boolean(searchParams.get('visitId'))}
          onDeclineId={setDeclineId}
          onDeclineReason={setDeclineReason}
          onOrderUpdate={(order, status, reason) => void updateOrder(order, status, reason)}
          onReportFile={setReportFile}
          onSelectedOrders={setSelectedOrders}
          onUpload={(event) => void uploadReport(event)}
          reportFile={reportFile}
          savingOrder={savingOrder}
          selectedOrders={selectedOrders}
          uploading={uploading}
          visit={visit}
        />
      ) : null}
    </>
  )
}

function LabVisitWorkspace({
  declineId,
  declineReason,
  requiresVerificationForNewOrders,
  onDeclineId,
  onDeclineReason,
  onOrderUpdate,
  onReportFile,
  onSelectedOrders,
  onUpload,
  reportFile,
  savingOrder,
  selectedOrders,
  uploading,
  visit,
}: {
  declineId: string
  declineReason: string
  requiresVerificationForNewOrders: boolean
  onDeclineId: (id: string) => void
  onDeclineReason: (reason: string) => void
  onOrderUpdate: (order: LabOrder, status: LabOrderStatus, reason?: string) => void
  onReportFile: (file: File | null) => void
  onSelectedOrders: (ids: string[]) => void
  onUpload: (event: FormEvent<HTMLFormElement>) => void
  reportFile: File | null
  savingOrder: string
  selectedOrders: string[]
  uploading: boolean
  visit: LabVisit
}) {
  const reportableOrders = visit.orders.filter((order) => order.status === 'completed')
  return (
    <section className="panel lab-visit-panel">
      <div className="lab-visit-heading">
        <div><p className="eyebrow">VERIFIED VISIT · {visit.visit_code}</p><h2>{visit.patient_name}</h2><p>Patient ID {visit.patient_code} · Visit date {visit.visit_date}</p></div>
        <span className="lab-status-pill">{orderStatusLabel(visit.visit_status as LabOrderStatus)}</span>
      </div>
      <h3>Ordered tests</h3>
      {visit.orders.length === 0 ? <p className="patient-state">No tests are attached to this visit.</p> : null}
      <div className="lab-order-list">
        {visit.orders.map((order) => {
          const nextStatus = nextOrderStatus[order.status]
          return (
            <article className="lab-order" key={order.id}>
              <div className="lab-order__details"><strong>{order.name}</strong><span>{order.code} · ₹{(order.price_paise / 100).toFixed(2)}</span>{order.status_reason ? <small>{order.status_reason}</small> : null}</div>
              <span className={`lab-order__status lab-order__status--${order.status}`}>{orderStatusLabel(order.status)}</span>
              {nextStatus ? (
                order.status === 'ordered' && requiresVerificationForNewOrders ? (
                  <Link className="button button--secondary button--small" to={`/lab/verify?patientCode=${encodeURIComponent(visit.patient_code)}`}>Verify to process new order</Link>
                ) : (
                  <div className="lab-order__actions">
                    <Button disabled={savingOrder === order.id} onClick={() => onOrderUpdate(order, nextStatus)} size="small" variant="secondary">{savingOrder === order.id ? 'Saving…' : orderStatusLabel(nextStatus)}</Button>
                    {declineId === order.id ? (
                      <form className="lab-decline-form" onSubmit={(event) => {
                        event.preventDefault()
                        onOrderUpdate(order, 'declined', declineReason.trim())
                      }}>
                        <input aria-label={`Reason to decline ${order.name}`} maxLength={500} onChange={(event) => onDeclineReason(event.target.value)} placeholder="Reason required" required value={declineReason} />
                        <Button disabled={savingOrder === order.id || !declineReason.trim()} size="small" type="submit">Confirm decline</Button>
                      </form>
                    ) : <Button onClick={() => onDeclineId(order.id)} size="small" variant="secondary">Decline</Button>}
                  </div>
                )
              ) : null}
            </article>
          )
        })}
      </div>
      {reportableOrders.length ? (
        <form className="lab-report-upload" onSubmit={onUpload}>
          <div><h3>Upload a completed report</h3><p>PDF only, maximum 10 MB. Link it to the completed tests it contains.</p></div>
          <label className="lab-file-input">
            <span className="lab-file-input__button"><FileText aria-hidden="true" size={15} /> Choose PDF</span>
            <span aria-live="polite" className="lab-file-input__filename">
              {reportFile?.name ?? 'No file selected'}
            </span>
            <input
              accept="application/pdf,.pdf"
              aria-label="Choose completed laboratory report PDF"
              onChange={(event) => onReportFile(event.target.files?.[0] ?? null)}
              required
              type="file"
            />
          </label>
          <div className="lab-report-tests">
            {reportableOrders.map((order) => (
              <label className="lab-report-test" key={order.id}>
                <input checked={selectedOrders.includes(order.id)} onChange={(event) => onSelectedOrders(event.target.checked ? [...selectedOrders, order.id] : selectedOrders.filter((id) => id !== order.id))} type="checkbox" />
                <span>{order.name}</span>
              </label>
            ))}
          </div>
          <Button disabled={uploading || !reportFile || selectedOrders.length === 0} type="submit">{uploading ? 'Uploading securely…' : 'Upload report'}</Button>
        </form>
      ) : null}
      <div className="lab-visit-reports">
        <h3>Uploaded reports</h3>
        {visit.reports.length === 0 ? <p className="patient-state">No report has been uploaded for this visit.</p> : visit.reports.map((report) => <LabReportCard key={report.id} report={report} />)}
      </div>
    </section>
  )
}

export function LaboratoryReportsPage() {
  const [reports, setReports] = useState<LabReport[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<LabReport[]>('/lab/reports')
      .then((result) => { if (active) setReports(result) })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load reports.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  return (
    <>
      <div className="page-heading"><div><p className="eyebrow">LABORATORY WORKSPACE</p><h1>Completed report history</h1><p className="page-heading__subtitle">Previously uploaded reports remain available even when no patient is currently verified.</p></div></div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <section className="panel lab-history-panel">
        {loading ? <p className="patient-state" aria-live="polite">Loading reports…</p> : null}
        {!loading && !error && reports.length === 0 ? <EmptyState description="Uploaded laboratory reports will appear here." title="No completed reports yet" /> : null}
        {reports.map((report) => <LabReportCard key={report.id} report={report} />)}
      </section>
    </>
  )
}
