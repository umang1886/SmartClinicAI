import { useState } from 'react'
import {
  Activity,
  CalendarDays,
  CheckCircle2,
  ClipboardList,
  FileText,
  FlaskConical,
  LayoutDashboard,
  LogOut,
  Menu,
  Pill,
  ShieldCheck,
  Settings,
  Users,
  X,
} from 'lucide-react'
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth, type UserRole } from '../auth/AuthContext'
import { Button } from '../components/ui/Button'

type NavItem = { label: string; path: string; icon: typeof LayoutDashboard }

const staffNavigation: Record<Exclude<UserRole, 'patient'>, NavItem[]> = {
  receptionist: [
    { label: 'Overview', path: '/reception', icon: LayoutDashboard },
    { label: 'Appointments', path: '/reception/appointments', icon: CalendarDays },
    { label: 'Live queue', path: '/reception/queue', icon: ClipboardList },
    { label: 'Patients', path: '/reception/patients', icon: Users },
    { label: 'Billing', path: '/reception/billing', icon: FileText },
  ],
  doctor: [
    { label: 'Today’s queue', path: '/doctor', icon: LayoutDashboard },
    { label: 'Patient records', path: '/doctor/patients', icon: Users },
  ],
  lab_staff: [
    { label: 'Dashboard', path: '/lab', icon: LayoutDashboard },
    { label: 'New Orders', path: '/lab/worklist/ordered', icon: ClipboardList },
    { label: 'Samples Collected', path: '/lab/worklist/sample_collected', icon: ClipboardList },
    { label: 'In Progress', path: '/lab/worklist/in_progress', icon: FlaskConical },
    { label: 'Reports to Upload', path: '/lab/worklist/reports_to_upload', icon: FileText },
    { label: 'Completed Today', path: '/lab/worklist/completed_today', icon: CheckCircle2 },
    { label: 'Verify patient', path: '/lab/verify', icon: ClipboardList },
    { label: 'Completed reports', path: '/lab/reports', icon: FileText },
  ],
  pharmacist: [
    { label: 'Dashboard', path: '/pharmacy', icon: LayoutDashboard },
    { label: 'Dispensing', path: '/pharmacy/dispensing', icon: Pill },
    { label: 'Inventory', path: '/pharmacy/inventory', icon: ClipboardList },
    { label: 'Stock history', path: '/pharmacy/history', icon: FileText },
  ],
}

const roleLabels: Record<UserRole, string> = {
  patient: 'Patient',
  receptionist: 'Receptionist / Admin',
  doctor: 'Doctor',
  lab_staff: 'Laboratory staff',
  pharmacist: 'Pharmacist',
}

function Brand() {
  return (
    <Link aria-label="SmartClinic home" className="brand role-brand" to="/">
      <span className="brand__mark"><Activity aria-hidden="true" size={18} /></span>
      <span className="brand__name">smartclinic<span>AI</span></span>
    </Link>
  )
}

function usePageTitle(items: NavItem[], root: string) {
  const { pathname } = useLocation()
  return items.find((item) => item.path === pathname)?.label
    ?? (pathname === root ? items[0]?.label : 'Workspace')
}

export function StaffLayout({ role }: { role: Exclude<UserRole, 'patient'> }) {
  const { profile, signOut } = useAuth()
  const navigate = useNavigate()
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const navigation = staffNavigation[role]
  const root = navigation[0]?.path ?? '/'
  const title = usePageTitle(navigation, root)
  const [logoutError, setLogoutError] = useState('')

  async function logout() {
    try {
      await signOut()
      navigate('/staff/login', { replace: true })
    } catch (error) {
      setLogoutError(error instanceof Error ? error.message : 'Could not sign out.')
    }
  }

  return (
    <div className="role-shell">
      <aside className={`sidebar role-sidebar${mobileNavOpen ? ' sidebar--open' : ''}`}>
        <div className="brand-row">
          <Brand />
          <button aria-label="Close navigation" className="icon-button sidebar__close" onClick={() => setMobileNavOpen(false)} type="button"><X size={18} /></button>
        </div>
        <div className="clinic-switcher">
          <span className="clinic-switcher__avatar">SC</span>
          <span className="clinic-switcher__text"><strong>Shah Clinic</strong><span>Ahmedabad, Gujarat</span></span>
        </div>
        <div className="sidebar__section-label">WORKSPACE</div>
        <nav aria-label={`${roleLabels[role]} navigation`} className="sidebar__nav">
          {navigation.map(({ icon: Icon, label, path }) => (
            <Link
              aria-current={title === label ? 'page' : undefined}
              className={`nav-link${title === label ? ' nav-link--active' : ''}`}
              key={path}
              onClick={() => setMobileNavOpen(false)}
              to={path}
            >
              <Icon aria-hidden="true" size={17} strokeWidth={1.8} />
              <span>{label}</span>
            </Link>
          ))}
        </nav>
        {role === 'receptionist' ? (
          <>
            <div className="sidebar__section-label sidebar__section-label--lower">CLINIC</div>
            <Link className="nav-link" onClick={() => setMobileNavOpen(false)} to="/reception/settings">
              <Settings aria-hidden="true" size={17} strokeWidth={1.8} /><span>Settings</span>
            </Link>
          </>
        ) : null}
        <div className="sidebar__footer">
          <div className="user-avatar">{profile?.full_name.slice(0, 1).toUpperCase() ?? 'S'}</div>
          <div className="sidebar__user"><strong>{profile?.full_name}</strong><span>{roleLabels[role]}</span></div>
          <button aria-label="Sign out" className="icon-button" onClick={() => void logout()} type="button"><LogOut size={17} /></button>
        </div>
      </aside>
      {mobileNavOpen ? <button aria-label="Close navigation backdrop" className="sidebar-backdrop" onClick={() => setMobileNavOpen(false)} type="button" /> : null}
      <main className="main-panel">
        <header className="topbar">
          <button aria-label="Open navigation" className="icon-button topbar__menu" onClick={() => setMobileNavOpen(true)} type="button"><Menu size={19} /></button>
          <div className="breadcrumb">{roleLabels[role]} <span>/</span> {title}</div>
          <div className="topbar__right"><span className="topbar__role">{roleLabels[role]}</span></div>
        </header>
        <div className="page-content">
          {logoutError ? <p className="auth-alert auth-alert--error" role="alert">{logoutError}</p> : null}
          {role === 'receptionist' || role === 'doctor' || role === 'lab_staff' || role === 'pharmacist' ? (
            <Outlet />
          ) : (
            <PanelPlaceholder role={role} title={title ?? 'Workspace'} />
          )}
        </div>
      </main>
    </div>
  )
}

const patientNavigation: NavItem[] = [
  { label: 'Home', path: '/patient', icon: LayoutDashboard },
  { label: 'Appointments', path: '/patient/appointments', icon: CalendarDays },
  { label: 'Profile', path: '/patient/profile', icon: Users },
  { label: 'History', path: '/patient/history', icon: ClipboardList },
  { label: 'Reports', path: '/patient/reports', icon: FileText },
  { label: 'Bills', path: '/patient/bills', icon: FileText },
]

export function PatientLayout() {
  const { profile, signOut } = useAuth()
  const navigate = useNavigate()
  const title = usePageTitle(patientNavigation, '/patient')
  const [logoutError, setLogoutError] = useState('')

  async function logout() {
    try {
      await signOut()
      navigate('/login', { replace: true })
    } catch (error) {
      setLogoutError(error instanceof Error ? error.message : 'Could not sign out.')
    }
  }

  return (
    <div className="patient-shell">
      <header className="patient-topbar">
        <Brand />
        <nav aria-label="Patient navigation" className="patient-nav">
          {patientNavigation.map(({ label, path }) => (
            <Link aria-current={title === label ? 'page' : undefined} className={title === label ? 'patient-nav__active' : ''} key={path} to={path}>{label}</Link>
          ))}
        </nav>
        <div className="patient-account">
          <span>{profile?.full_name}</span>
          <Button onClick={() => void logout()} size="small" variant="secondary"><LogOut size={14} /> Sign out</Button>
        </div>
      </header>
      <main className="patient-content">
        <div className="patient-welcome">
          <div><p className="eyebrow">PATIENT PORTAL</p><h1>{title === 'Home' ? `Welcome, ${profile?.full_name}` : title}</h1></div>
          {profile?.patient_code ? <div className="patient-id"><span>Patient ID</span><strong>{profile.patient_code}</strong></div> : null}
        </div>
        {logoutError ? <p className="auth-alert auth-alert--error" role="alert">{logoutError}</p> : null}
        <Outlet />
      </main>
      <nav aria-label="Patient mobile navigation" className="patient-bottom-nav">
        {patientNavigation.map(({ label, path, icon: Icon }) => (
          <Link aria-current={title === label ? 'page' : undefined} className={title === label ? 'patient-bottom-nav__active' : ''} key={path} to={path}>
            <Icon aria-hidden="true" size={18} /><span>{label}</span>
          </Link>
        ))}
      </nav>
    </div>
  )
}

function PanelPlaceholder({ role, title }: { role: Exclude<UserRole, 'patient'>; title: string }) {
  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">{roleLabels[role].toUpperCase()} WORKSPACE</p><h1>{title}</h1><p className="page-heading__subtitle">You are signed in with the {roleLabels[role].toLowerCase()} role.</p></div>
      </div>
      <section className="panel placeholder-panel">
        <div className="empty-state">
          <div aria-hidden="true" className="empty-state__mark"><ShieldCheck size={18} /></div>
          <h3>Your workspace is protected</h3>
          <p>This panel is restricted to authorised {roleLabels[role].toLowerCase()} accounts. Panel workflows arrive in later implementation phases.</p>
        </div>
      </section>
    </>
  )
}
