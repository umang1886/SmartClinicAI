import { useMemo, useState, type FormEvent, type ReactNode } from 'react'
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  CalendarDays,
  ChevronDown,
  ClipboardList,
  Clock3,
  FileText,
  LayoutDashboard,
  Menu,
  MoreHorizontal,
  Plus,
  Search,
  Settings,
  Users,
  X,
} from 'lucide-react'
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { AuthProvider, useAuth, type UserRole } from './auth/AuthContext'
import {
  ForgotPasswordPage,
  HomePage,
  PatientLoginPage,
  RegisterPage,
  RegistrationOtpPage,
  ResetPasswordPage,
  roleHome,
  StaffLoginPage,
  UnavailableAuthNotice,
} from './auth/AuthPages'
import { Badge } from './components/ui/Badge'
import { Button } from './components/ui/Button'
import { EmptyState } from './components/ui/EmptyState'
import { Input } from './components/ui/Input'
import { Modal } from './components/ui/Modal'
import { Select } from './components/ui/Select'
import { Table, type TableColumn } from './components/ui/Table'
import { Toast } from './components/ui/Toast'
import { PatientLayout, StaffLayout } from './layouts/RoleLayouts'
import { PatientBillsPage, ReceptionBillingPage } from './billing/BillingPages'
import {
  PatientAppointmentsPage,
  PatientHomePage,
  PatientPlaceholderPage,
  PatientProfilePage,
  PatientReportsPage,
} from './patient/PatientPages'
import {
  ReceptionAppointmentsPage,
  ReceptionPatientsPage,
  ReceptionPlaceholderPage,
} from './reception/ReceptionPages'
import {
  ReceptionDashboardPage,
  ReceptionQueuePage,
  ReceptionSettingsPage,
} from './reception/ReceptionPhase4Pages'
import {
  DoctorPatientRecordPage,
  DoctorPatientSearchPage,
  DoctorQueuePage,
} from './doctor/DoctorPages'
import {
  LaboratoryDashboardPage,
  LaboratoryReportsPage,
  LaboratoryVerificationPage,
  LaboratoryWorklistPage,
} from './lab/LaboratoryPages'
import {
  PharmacyDashboardPage,
  PharmacyDispensingPage,
  PharmacyHistoryPage,
  PharmacyInventoryPage,
} from './pharmacy/PharmacyPages'

type Appointment = {
  id: string
  patient: string
  patientCode: string
  doctor: string
  time: string
  reason: string
  status: 'Checked in' | 'Confirmed' | 'Waiting'
}

const initialAppointments: Appointment[] = [
  { id: 'a1', patient: 'Ananya Patel', patientCode: 'SC-2026-00124', doctor: 'Dr. Meera Shah', time: '09:30 AM', reason: 'Follow-up', status: 'Checked in' },
  { id: 'a2', patient: 'Rohan Desai', patientCode: 'SC-2026-00118', doctor: 'Dr. Arjun Rao', time: '10:00 AM', reason: 'General consultation', status: 'Waiting' },
  { id: 'a3', patient: 'Nisha Mehta', patientCode: 'SC-2026-00131', doctor: 'Dr. Meera Shah', time: '10:30 AM', reason: 'Headache', status: 'Confirmed' },
  { id: 'a4', patient: 'Karan Joshi', patientCode: 'SC-2026-00097', doctor: 'Dr. Arjun Rao', time: '11:00 AM', reason: 'Annual check-up', status: 'Confirmed' },
  { id: 'a5', patient: 'Priya Nair', patientCode: 'SC-2026-00106', doctor: 'Dr. Meera Shah', time: '11:30 AM', reason: 'Test review', status: 'Confirmed' },
]

const navigation = [
  { label: 'Overview', icon: LayoutDashboard },
  { label: 'Appointments', icon: CalendarDays },
  { label: 'Live queue', icon: ClipboardList },
  { label: 'Patients', icon: Users },
  { label: 'Billing', icon: FileText },
  { label: 'Components', icon: Activity },
]

function statusTone(status: Appointment['status']) {
  if (status === 'Checked in') return 'success'
  if (status === 'Waiting') return 'warning'
  return 'info'
}

function ReceptionPreview() {
  const [activePage, setActivePage] = useState('Overview')
  const [appointments, setAppointments] = useState(initialAppointments)
  const [search, setSearch] = useState('')
  const [modalOpen, setModalOpen] = useState(false)
  const [toastMessage, setToastMessage] = useState('')
  const [mobileNavOpen, setMobileNavOpen] = useState(false)

  const filteredAppointments = useMemo(() => {
    const query = search.trim().toLowerCase()
    if (!query) return appointments
    return appointments.filter((appointment) =>
      [appointment.patient, appointment.patientCode, appointment.doctor, appointment.reason]
        .some((value) => value.toLowerCase().includes(query)),
    )
  }, [appointments, search])

  const columns: TableColumn<Appointment>[] = [
    {
      key: 'patient',
      header: 'Patient',
      render: (appointment) => (
        <div className="patient-cell">
          <span className="patient-cell__name">{appointment.patient}</span>
          <span className="patient-cell__code">{appointment.patientCode}</span>
        </div>
      ),
    },
    { key: 'time', header: 'Time', render: (appointment) => appointment.time },
    { key: 'doctor', header: 'Doctor', render: (appointment) => appointment.doctor },
    { key: 'reason', header: 'Visit reason', render: (appointment) => appointment.reason },
    {
      key: 'status',
      header: 'Status',
      render: (appointment) => <Badge tone={statusTone(appointment.status)}>{appointment.status}</Badge>,
    },
    {
      key: 'actions',
      header: '',
      align: 'right',
      render: (appointment) => (
        <button
          aria-label={`More actions for ${appointment.patient}`}
          className="icon-button"
          onClick={() => {
            if (appointment.status === 'Confirmed') {
              setAppointments((current) =>
                current.map((item) => item.id === appointment.id ? { ...item, status: 'Checked in' } : item),
              )
              setToastMessage(`${appointment.patient} checked in`)
            } else {
              setToastMessage(`Showing visit details for ${appointment.patient}`)
            }
          }}
          type="button"
        >
          <MoreHorizontal size={18} />
        </button>
      ),
    },
  ]

  function addAppointment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const formData = new FormData(event.currentTarget)
    const patient = String(formData.get('patient') ?? '').trim()
    const doctor = String(formData.get('doctor') ?? '')
    if (!patient) return

    setAppointments((current) => [
      {
        id: crypto.randomUUID(),
        patient,
        patientCode: 'New patient',
        doctor,
        time: '12:00 PM',
        reason: String(formData.get('reason') ?? 'Consultation'),
        status: 'Confirmed',
      },
      ...current,
    ])
    setSearch('')
    setModalOpen(false)
    setToastMessage('Appointment added to today’s schedule')
  }

  return (
    <div className="app-shell">
      <aside className={`sidebar${mobileNavOpen ? ' sidebar--open' : ''}`}>
        <div className="brand">
          <span className="brand__mark"><Activity aria-hidden="true" size={18} /></span>
          <span className="brand__name">smartclinic<span>AI</span></span>
          <button aria-label="Close navigation" className="icon-button sidebar__close" onClick={() => setMobileNavOpen(false)} type="button">
            <X size={18} />
          </button>
        </div>

        <div className="clinic-switcher">
          <span className="clinic-switcher__avatar">SC</span>
          <span className="clinic-switcher__text">
            <strong>Shah Clinic</strong>
            <span>Ahmedabad, Gujarat</span>
          </span>
          <ChevronDown aria-hidden="true" size={15} />
        </div>

        <div className="sidebar__section-label">WORKSPACE</div>
        <nav aria-label="Main navigation" className="sidebar__nav">
          {navigation.map(({ icon: Icon, label }) => (
            <button
              aria-current={activePage === label ? 'page' : undefined}
              className={`nav-link${activePage === label ? ' nav-link--active' : ''}`}
              key={label}
              onClick={() => {
                setActivePage(label)
                setMobileNavOpen(false)
              }}
              type="button"
            >
              <Icon aria-hidden="true" size={17} strokeWidth={1.8} />
              <span>{label}</span>
              {label === 'Live queue' ? <span className="nav-link__count">4</span> : null}
            </button>
          ))}
        </nav>

        <div className="sidebar__section-label sidebar__section-label--lower">CLINIC</div>
        <button className="nav-link" onClick={() => setToastMessage('Clinic settings are part of the next phase')} type="button">
          <Settings aria-hidden="true" size={17} strokeWidth={1.8} />
          <span>Settings</span>
        </button>

        <div className="sidebar__footer">
          <div className="user-avatar">AM</div>
          <div className="sidebar__user">
            <strong>Alex Morgan</strong>
            <span>Receptionist</span>
          </div>
          <button aria-label="Account options" className="icon-button" onClick={() => setToastMessage('Signed in as Alex Morgan')} type="button">
            <MoreHorizontal size={18} />
          </button>
        </div>
      </aside>

      {mobileNavOpen ? <button aria-label="Close navigation backdrop" className="sidebar-backdrop" onClick={() => setMobileNavOpen(false)} type="button" /> : null}

      <main className="main-panel">
        <header className="topbar">
          <button aria-label="Open navigation" className="icon-button topbar__menu" onClick={() => setMobileNavOpen(true)} type="button">
            <Menu size={19} />
          </button>
          <div className="breadcrumb">Reception <span>/</span> {activePage}</div>
          <div className="topbar__right">
            <div className="topbar__date"><CalendarDays size={15} /> Sunday, 27 Dec 2026</div>
            <span className="topbar__divider" />
            <div aria-label="Alex Morgan" className="user-avatar user-avatar--small">AM</div>
          </div>
        </header>

        <div className="page-content">
          {activePage === 'Components' ? (
            <ComponentPreview onToast={() => setToastMessage('Changes saved successfully')} />
          ) : activePage === 'Overview' ? (
            <>
              <div className="page-heading">
                <div>
                  <p className="eyebrow">SUNDAY, DECEMBER 27</p>
                  <h1>Good morning, Alex</h1>
                  <p className="page-heading__subtitle">Here’s what’s happening at Shah Clinic today.</p>
                </div>
                <Button onClick={() => setModalOpen(true)}><Plus aria-hidden="true" size={17} /> New appointment</Button>
              </div>

              <section aria-label="Today's clinic activity" className="metrics-strip">
                <Metric label="Appointments today" value="18" delta="+3 vs yesterday" direction="up" onClick={() => setActivePage('Appointments')} />
                <Metric label="Waiting patients" value="4" delta="2 checked in" direction="neutral" onClick={() => setActivePage('Live queue')} />
                <Metric label="Checked in" value="7" delta="Next at 10:00 AM" direction="up" onClick={() => setActivePage('Live queue')} />
                <Metric label="Pending bills" value="3" delta="₹2,450 outstanding" direction="down" onClick={() => setActivePage('Billing')} />
              </section>

              <section className="panel appointment-panel">
                <div className="panel__header">
                  <div>
                    <h2>Today’s appointments</h2>
                    <p className="panel__subheading">Appointments and walk-ins scheduled for today</p>
                  </div>
                  <Button onClick={() => setActivePage('Appointments')} size="small" variant="secondary">View all</Button>
                </div>

                <div className="table-toolbar">
                  <label className="search-field">
                    <Search aria-hidden="true" size={16} />
                    <input
                      aria-label="Search appointments"
                      onChange={(event) => setSearch(event.target.value)}
                      placeholder="Search patient, ID or doctor"
                      value={search}
                    />
                    {search ? <button aria-label="Clear search" className="icon-button search-field__clear" onClick={() => setSearch('')} type="button"><X size={15} /></button> : null}
                  </label>
                  <Button onClick={() => setToastMessage('Showing all appointment statuses')} size="small" variant="quiet">
                    <ClipboardList size={15} /> All statuses <ChevronDown size={14} />
                  </Button>
                </div>
                {filteredAppointments.length ? (
                  <Table
                    caption="Today's patient appointments"
                    columns={columns}
                    getRowKey={(appointment) => appointment.id}
                    rows={filteredAppointments}
                  />
                ) : (
                  <EmptyState description="Try a different patient name, ID, or doctor." title="No appointments found" />
                )}
                <div className="panel__footer">
                  Showing {filteredAppointments.length} of {appointments.length} appointments
                  <button className="text-button" onClick={() => setActivePage('Appointments')} type="button">Open schedule</button>
                </div>
              </section>

              <div className="lower-grid">
                <section className="panel queue-panel">
                  <div className="panel__header panel__header--compact">
                    <div><h2>Live queue</h2><p className="panel__subheading">Updated just now</p></div>
                    <Button onClick={() => setActivePage('Live queue')} size="small" variant="quiet">Open queue <ArrowUpRight size={14} /></Button>
                  </div>
                  <div className="queue-summary">
                    <QueueItem label="Waiting" count="4" tone="warning" />
                    <QueueItem label="With doctor" count="2" tone="info" />
                    <QueueItem label="Ready for billing" count="1" tone="success" />
                  </div>
                </section>
                <section className="panel schedule-panel">
                  <div className="panel__header panel__header--compact">
                    <div><h2>Clinic hours</h2><p className="panel__subheading">Sunday schedule</p></div>
                    <Clock3 aria-hidden="true" className="muted-icon" size={18} />
                  </div>
                  <div className="schedule-row"><span>Consultations</span><strong>09:00 AM – 02:00 PM</strong></div>
                  <div className="schedule-row"><span>Next available slot</span><strong>12:00 PM</strong></div>
                </section>
              </div>
              <p className="preview-notice">Phase 0 preview · Sample data only · No patient records are connected</p>
            </>
          ) : (
            <PlaceholderPage page={activePage} onBack={() => setActivePage('Overview')} />
          )}
        </div>
      </main>

      <Modal onClose={() => setModalOpen(false)} open={modalOpen} title="Add an appointment">
        <form className="appointment-form" onSubmit={addAppointment}>
          <Input autoFocus label="Patient name" name="patient" placeholder="Enter patient name" required />
          <Select
            label="Doctor"
            name="doctor"
            options={[
              { label: 'Dr. Meera Shah', value: 'Dr. Meera Shah' },
              { label: 'Dr. Arjun Rao', value: 'Dr. Arjun Rao' },
            ]}
          />
          <Input label="Reason for visit" name="reason" placeholder="e.g. Follow-up" />
          <div className="modal__actions">
            <Button onClick={() => setModalOpen(false)} type="button" variant="secondary">Cancel</Button>
            <Button type="submit">Add appointment</Button>
          </div>
          <p className="form-note">This preview saves changes in your current browser session only.</p>
        </form>
      </Modal>
      <Toast message={toastMessage} onClose={() => setToastMessage('')} open={Boolean(toastMessage)} />
    </div>
  )
}

function Metric({ delta, direction, label, onClick, value }: { delta: string; direction: 'up' | 'down' | 'neutral'; label: string; onClick: () => void; value: string }) {
  const Icon = direction === 'down' ? ArrowDownRight : ArrowUpRight
  return (
    <button className="metric metric--link" onClick={onClick} type="button">
      <span className="metric__label">{label}</span>
      <strong className="metric__value">{value}</strong>
      <span className={`metric__delta metric__delta--${direction}`}>
        {direction !== 'neutral' ? <Icon aria-hidden="true" size={13} /> : null}
        {delta}
      </span>
    </button>
  )
}

function QueueItem({ count, label, tone }: { count: string; label: string; tone: 'warning' | 'info' | 'success' }) {
  return (
    <div className="queue-item">
      <Badge tone={tone}>{label}</Badge>
      <strong>{count}</strong>
    </div>
  )
}

function PlaceholderPage({ onBack, page }: { onBack: () => void; page: string }) {
  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTION WORKSPACE</p><h1>{page}</h1></div>
        <Button onClick={onBack} variant="secondary">Back to overview</Button>
      </div>
      <section className="panel placeholder-panel">
        <EmptyState
          action={<Button onClick={onBack} variant="secondary">Return to overview</Button>}
          description="This area is part of a later implementation phase. The navigation is here to preview the workspace structure."
          title={`${page} is coming in a later phase`}
        />
      </section>
    </>
  )
}

function ComponentPreview({ onToast }: { onToast: () => void }) {
  const [modalOpen, setModalOpen] = useState(false)
  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">PHASE 0 FOUNDATION</p><h1>UI components</h1><p className="page-heading__subtitle">Reusable building blocks from the SmartClinic design system.</p></div>
        <Button onClick={onToast}><FileText size={16} /> Save changes</Button>
      </div>
      <div className="component-grid">
        <section className="panel component-panel">
          <h2>Buttons</h2><p className="panel__subheading">Clear actions, restrained emphasis</p>
          <div className="component-row"><Button>Primary action</Button><Button variant="secondary">Secondary</Button><Button variant="quiet">Quiet</Button><Button variant="danger">Delete</Button></div>
        </section>
        <section className="panel component-panel">
          <h2>Status labels</h2><p className="panel__subheading">Words always accompany color</p>
          <div className="component-row"><Badge tone="success">Paid</Badge><Badge tone="warning">Waiting</Badge><Badge tone="danger">Overdue</Badge><Badge tone="info">Confirmed</Badge><Badge>Draft</Badge></div>
        </section>
        <section className="panel component-panel">
          <h2>Form fields</h2><p className="panel__subheading">Labels above controls, errors beside the field</p>
          <div className="component-form-preview">
            <Input label="Patient name" placeholder="e.g. Aditi Shah" />
            <Select label="Visit type" options={[{ label: 'Consultation', value: 'consultation' }, { label: 'Follow-up', value: 'follow_up' }]} />
            <Input error="Enter a valid mobile number" label="Mobile number" placeholder="+91 98765 43210" />
          </div>
        </section>
        <section className="panel component-panel">
          <h2>Table</h2><p className="panel__subheading">Compact rows for staff workflows</p>
          <Table
            columns={[
              { key: 'name', header: 'Patient', render: (row: { name: string; time: string }) => row.name },
              { key: 'time', header: 'Time', align: 'right', render: (row: { name: string; time: string }) => row.time },
            ]}
            getRowKey={(row: { name: string }) => row.name}
            rows={[{ name: 'Aditi Shah', time: '10:00 AM' }, { name: 'Dev Patel', time: '10:30 AM' }]}
          />
        </section>
        <section className="panel component-panel">
          <h2>Dialog and notification</h2><p className="panel__subheading">Focused, dismissible feedback</p>
          <div className="component-row"><Button onClick={() => setModalOpen(true)} variant="secondary">Open dialog</Button><Button onClick={onToast} variant="secondary">Show success toast</Button></div>
          <Modal onClose={() => setModalOpen(false)} open={modalOpen} title="Confirm check-in">
            <p className="modal-copy">Check in Aditi Shah for her 10:00 AM appointment?</p>
            <div className="modal__actions"><Button onClick={() => setModalOpen(false)} variant="secondary">Cancel</Button><Button onClick={() => { setModalOpen(false); onToast() }}>Check in</Button></div>
          </Modal>
        </section>
        <section className="panel component-panel component-panel--empty">
          <h2>Empty state</h2><p className="panel__subheading">Helpful next steps, no placeholder charts</p>
          <EmptyState description="Try another date or add a new patient to start building the schedule." title="No appointments yet" action={<Button onClick={onToast} size="small">Add appointment</Button>} />
        </section>
      </div>
      <p className="preview-notice">Component preview · Buttons and forms are interactive examples</p>
    </>
  )
}

function RoleAccess({
  allowedRoles,
  children,
}: {
  allowedRoles: UserRole[]
  children: ReactNode
}) {
  const { pathname } = useLocation()
  const { profile, status } = useAuth()

  if (status === 'loading') {
    return <main className="auth-page"><section aria-live="polite" className="auth-card"><p className="eyebrow">SECURE SIGN IN</p><h1>Checking your account…</h1><p className="auth-description">Verifying your session with SmartClinic.</p></section></main>
  }
  if (status === 'unconfigured') {
    return <main className="auth-page"><section className="auth-card"><p className="eyebrow">CONFIGURATION REQUIRED</p><h1>Authentication is not configured</h1><p className="auth-description">Set the Supabase URL and publishable anon key in <code>frontend/.env.local</code>, then restart the frontend.</p><Link className="button button--secondary button--medium" to="/">Clinic home</Link></section></main>
  }
  if (status === 'unavailable') return <main className="auth-page"><UnavailableAuthNotice /></main>
  if (status === 'anonymous' || status === 'unregistered' || !profile) {
    const staffRoute = allowedRoles.some((role) => role !== 'patient')
    return <Navigate replace state={{ from: pathname }} to={staffRoute ? '/staff/login' : '/login'} />
  }
  if (!allowedRoles.includes(profile.role)) return <Navigate replace to={roleHome(profile.role)} />
  return children
}

function NotFoundPage() {
  return (
    <main className="auth-page">
      <section className="auth-card">
        <p className="eyebrow">PAGE NOT FOUND</p>
        <h1>This page isn’t available</h1>
        <p className="auth-description">Choose a panel sign-in page or return to the clinic home.</p>
        <div className="auth-links"><Link to="/">Clinic home</Link><Link to="/login">Patient login</Link><Link to="/staff/login">Staff login</Link></div>
      </section>
    </main>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route element={<HomePage />} path="/" />
        <Route element={<PatientLoginPage />} path="/login" />
        <Route element={<RegisterPage />} path="/register" />
        <Route element={<RegistrationOtpPage />} path="/verify-otp" />
        <Route element={<StaffLoginPage />} path="/staff/login" />
        <Route element={<ForgotPasswordPage />} path="/forgot-password" />
        <Route element={<ResetPasswordPage />} path="/reset-password" />
        <Route element={<ReceptionPreview />} path="/preview/*" />
        <Route element={<RoleAccess allowedRoles={['patient']}><PatientLayout /></RoleAccess>} path="/patient">
          <Route element={<PatientHomePage />} index />
          <Route element={<PatientAppointmentsPage />} path="appointments" />
          <Route element={<PatientProfilePage />} path="profile" />
          <Route element={<PatientPlaceholderPage title="Medical history" />} path="history" />
          <Route element={<PatientReportsPage />} path="reports" />
          <Route element={<PatientBillsPage />} path="bills" />
          <Route element={<PatientPlaceholderPage title="Patient portal" />} path="*" />
        </Route>
        <Route element={<RoleAccess allowedRoles={['receptionist']}><StaffLayout role="receptionist" /></RoleAccess>} path="/reception">
          <Route element={<ReceptionDashboardPage />} index />
          <Route element={<ReceptionAppointmentsPage />} path="appointments" />
          <Route element={<ReceptionPatientsPage />} path="patients" />
          <Route element={<ReceptionQueuePage />} path="queue" />
          <Route element={<ReceptionBillingPage />} path="billing" />
          <Route element={<ReceptionSettingsPage />} path="settings" />
          <Route element={<ReceptionPlaceholderPage />} path="*" />
        </Route>
        <Route element={<RoleAccess allowedRoles={['doctor']}><StaffLayout role="doctor" /></RoleAccess>} path="/doctor">
          <Route element={<DoctorQueuePage />} index />
          <Route element={<DoctorPatientSearchPage />} path="patients" />
          <Route element={<DoctorPatientRecordPage />} path="patients/:patientCode" />
        </Route>
        <Route element={<RoleAccess allowedRoles={['lab_staff']}><StaffLayout role="lab_staff" /></RoleAccess>} path="/lab">
          <Route element={<LaboratoryDashboardPage />} index />
          <Route element={<LaboratoryWorklistPage />} path="worklist/:section" />
          <Route element={<LaboratoryVerificationPage />} path="verify" />
          <Route element={<LaboratoryReportsPage />} path="reports" />
          <Route element={<LaboratoryDashboardPage />} path="*" />
        </Route>
        <Route element={<RoleAccess allowedRoles={['pharmacist']}><StaffLayout role="pharmacist" /></RoleAccess>} path="/pharmacy">
          <Route element={<PharmacyDashboardPage />} index />
          <Route element={<PharmacyDispensingPage />} path="dispensing" />
          <Route element={<PharmacyInventoryPage />} path="inventory" />
          <Route element={<PharmacyHistoryPage />} path="history" />
          <Route element={<PharmacyDashboardPage />} path="*" />
        </Route>
        <Route element={<NotFoundPage />} path="*" />
      </Routes>
    </AuthProvider>
  )
}
