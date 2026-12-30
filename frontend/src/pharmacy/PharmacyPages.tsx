import { useEffect, useState, type FormEvent } from 'react'
import { AlertTriangle, ArrowRight, Boxes, PackageCheck, Pill, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Button } from '../components/ui/Button'
import { Input } from '../components/ui/Input'
import { Select } from '../components/ui/Select'
import { authenticatedApiRequest } from '../lib/api'

type PharmacyDashboard = {
  pending_prescriptions: number
  medicines_to_dispense: number
  low_stock_medicines: number
  expiring_batches: number
  expired_batches: number
  near_expiry_days: number
}

type PharmacyAlert = {
  type: 'low_stock' | 'expiring' | 'expired'
  medicine_id: string
  medicine_name: string
  batch_id: string | null
  batch_no: string | null
  quantity: number
  min_stock: number | null
  expiry_date: string | null
}

type PharmacyPrescription = {
  id: string
  medicine_id: string
  medicine_name: string
  manufacturer: string
  unit: string
  dosage: string
  frequency: string
  duration: string
  quantity: number
  instructions: string
  status: 'pending' | 'dispensed' | 'unavailable' | 'declined'
  status_reason: string | null
  available_quantity: number
}

type PharmacyVisit = {
  id: string
  visit_code: string
  visit_date: string
  visit_status: string
  patient_code: string
  patient_name: string
  prescriptions: PharmacyPrescription[]
}

type InventoryItem = {
  id: string
  name: string
  manufacturer: string
  unit: string
  min_stock: number
  on_hand_quantity: number
  available_quantity: number
  nearest_expiry: string | null
  low_stock: boolean
}

type MedicineBatch = {
  id: string
  medicine_id: string
  medicine_name: string
  supplier_name: string | null
  batch_no: string
  expiry_date: string
  purchase_price_paise: number
  selling_price_paise: number
  qty_available: number
  expired: boolean
  expiring_soon: boolean
}

type Supplier = {
  id: string
  name: string
  phone: string | null
  email: string | null
  address: string
  is_active: boolean
}

type Purchase = { id: string; invoice_reference: string; item_count: number }
type StockMovement = {
  id: string
  movement_type: 'purchase' | 'dispense' | 'return' | 'damage' | 'expired'
  quantity: number
  medicine_name: string
  batch_no: string
  visit_code: string | null
  reason: string | null
  actor_name: string | null
  created_at: string
}
type VerificationChallenge = {
  masked_phone: string
  delivery_channel: 'sms' | 'whatsapp' | 'terminal' | 'patient_portal'
  expires_in_seconds: number
  resend_after_seconds: number
}

function formatCurrency(paise: number) {
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(paise / 100)
}

function formatDate(value: string | null) {
  return value
    ? new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium' }).format(new Date(value))
    : '—'
}

function titleCase(value: string) {
  return value.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

export function PharmacyDashboardPage() {
  const [dashboard, setDashboard] = useState<PharmacyDashboard | null>(null)
  const [alerts, setAlerts] = useState<PharmacyAlert[]>([])
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void Promise.all([
      authenticatedApiRequest<PharmacyDashboard>('/pharmacy/dashboard'),
      authenticatedApiRequest<PharmacyAlert[]>('/pharmacy/alerts'),
    ])
      .then(([counts, currentAlerts]) => {
        if (active) {
          setDashboard(counts)
          setAlerts(currentAlerts)
        }
      })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load the pharmacy dashboard.')
      })
    return () => { active = false }
  }, [])

  const metrics = [
    { label: 'Pending prescriptions', value: dashboard?.pending_prescriptions },
    { label: 'Medicines to dispense', value: dashboard?.medicines_to_dispense },
    { label: 'Low-stock medicines', value: dashboard?.low_stock_medicines },
    { label: `Near expiry · ${dashboard?.near_expiry_days ?? 60} days`, value: dashboard?.expiring_batches },
    { label: 'Expired batches', value: dashboard?.expired_batches },
  ]

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">PHARMACY WORKSPACE</p><h1>Pharmacy dashboard</h1><p className="page-heading__subtitle">Process approved prescriptions and monitor safe, available stock.</p></div>
        <Link className="button button--primary button--medium" to="/pharmacy/dispensing"><ShieldCheck size={15} /> Verify a patient</Link>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <section aria-label="Pharmacy workload" className="pharmacy-metrics">
        {metrics.map((metric) => (
          <article className="panel pharmacy-metric" key={metric.label}>
            <span>{metric.label}</span><strong>{metric.value ?? '—'}</strong>
          </article>
        ))}
      </section>
      <section className="panel pharmacy-panel">
        <div className="pharmacy-panel__heading"><div><p className="eyebrow">STOCK MONITOR</p><h2>Attention needed</h2></div><Link className="pharmacy-inline-link" to="/pharmacy/inventory">Manage inventory <ArrowRight size={14} /></Link></div>
        {alerts.length === 0 && !error ? <p className="pharmacy-empty">No low-stock or expiry alerts.</p> : null}
        <div className="pharmacy-alert-list">
          {alerts.slice(0, 8).map((alert) => (
            <article className="pharmacy-alert-row" key={`${alert.type}-${alert.batch_id ?? alert.medicine_id}`}>
              <span className={`pharmacy-alert-icon pharmacy-alert-icon--${alert.type}`}><AlertTriangle aria-hidden="true" size={15} /></span>
              <div><strong>{alert.medicine_name}{alert.batch_no ? ` · ${alert.batch_no}` : ''}</strong><span>{alert.type === 'low_stock' ? `${alert.quantity} usable · minimum ${alert.min_stock}` : `${alert.quantity} units · expires ${formatDate(alert.expiry_date)}`}</span></div>
              <span className={`pharmacy-alert-tag pharmacy-alert-tag--${alert.type}`}>{titleCase(alert.type)}</span>
            </article>
          ))}
        </div>
      </section>
      <section className="panel pharmacy-next-step">
        <span className="pharmacy-next-step__icon"><Pill aria-hidden="true" size={18} /></span>
        <div><h2>Dispense a verified prescription</h2><p>Verify the patient's identity before viewing their approved prescription. Stock is allocated by earliest expiry date.</p></div>
        <Link aria-label="Open dispensing" className="icon-button" to="/pharmacy/dispensing"><ArrowRight size={18} /></Link>
      </section>
    </>
  )
}

export function PharmacyDispensingPage() {
  const [patientCode, setPatientCode] = useState('')
  const [otp, setOtp] = useState('')
  const [challenge, setChallenge] = useState<VerificationChallenge | null>(null)
  const [visit, setVisit] = useState<PharmacyVisit | null>(null)
  const [loading, setLoading] = useState(false)
  const [savingItem, setSavingItem] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function requestCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setLoading(true)
    setError('')
    setMessage('')
    try {
      const result = await authenticatedApiRequest<VerificationChallenge>('/verification/request', {
        method: 'POST',
        body: { patient_code: patientCode.trim().toUpperCase(), purpose: 'pharmacy' },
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
        body: { patient_code: patientCode.trim().toUpperCase(), code: otp, purpose: 'pharmacy' },
      })
      const verifiedVisit = await authenticatedApiRequest<PharmacyVisit>(`/pharmacy/visits/${grant.visit_id}`)
      setVisit(verifiedVisit)
      setOtp('')
      setMessage('Patient verified. Prescription access is available for 30 minutes.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not verify this patient.')
    } finally {
      setLoading(false)
    }
  }

  async function processPrescription(itemId: string, payload: { status: 'dispensed' | 'unavailable' | 'declined'; quantity?: number; reason?: string }) {
    if (!visit) return
    setSavingItem(itemId)
    setError('')
    setMessage('')
    try {
      const updated = await authenticatedApiRequest<PharmacyVisit>(`/pharmacy/prescription-items/${itemId}`, {
        method: 'PATCH',
        body: payload,
      })
      setVisit(updated)
      setMessage(payload.status === 'dispensed' ? 'Prescription dispensed and stock movements recorded.' : 'Prescription item updated.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not process this prescription item.')
    } finally {
      setSavingItem('')
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">PRESCRIPTION DISPENSING</p><h1>Verify patient and dispense</h1><p className="page-heading__subtitle">Enter the Patient ID first. The approved prescription is hidden until OTP verification succeeds.</p></div>
      </div>
      <section className="panel pharmacy-verify-panel">
        <form className="pharmacy-verify-form" onSubmit={(event) => void requestCode(event)}>
          <Input autoComplete="off" label="Patient ID" maxLength={14} onChange={(event) => setPatientCode(event.target.value)} placeholder="SC-2026-00124" required value={patientCode} />
          <Button disabled={loading} type="submit">{loading ? 'Sending…' : challenge ? 'Resend code' : 'Send verification code'}</Button>
        </form>
        {challenge ? (
          <form className="pharmacy-verify-form pharmacy-verify-form--otp" onSubmit={(event) => void verifyCode(event)}>
            <Input autoComplete="one-time-code" inputMode="numeric" label="Six-digit verification code" maxLength={6} minLength={6} onChange={(event) => setOtp(event.target.value.replace(/\D/g, '').slice(0, 6))} pattern="[0-9]{6}" required value={otp} />
            <Button disabled={loading || otp.length !== 6} type="submit">{loading ? 'Verifying…' : 'Verify and open prescription'}</Button>
          </form>
        ) : null}
        {challenge ? <p className="pharmacy-muted">{challenge.delivery_channel === 'patient_portal' ? 'Code available in the patient portal' : challenge.delivery_channel === 'terminal' ? 'Code printed in the backend terminal' : `Code sent to ${challenge.masked_phone} by ${challenge.delivery_channel === 'sms' ? 'SMS' : 'WhatsApp'}`}; expires in five minutes. Resend is limited to once per 60 seconds.</p> : null}
        {message ? <p className="auth-alert auth-alert--success" role="status">{message}</p> : null}
        {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      </section>
      {visit ? (
        <section className="panel pharmacy-visit-panel">
          <div className="pharmacy-visit-heading">
            <div><p className="eyebrow">VERIFIED VISIT · {visit.visit_code}</p><h2>{visit.patient_name}</h2><p>Patient ID {visit.patient_code} · Visit date {formatDate(visit.visit_date)}</p></div>
            <span className="pharmacy-status-pill">{titleCase(visit.visit_status)}</span>
          </div>
          <h3>Approved medicines</h3>
          {visit.prescriptions.length === 0 ? <p className="pharmacy-empty">No prescription items are attached to this visit.</p> : null}
          <div className="pharmacy-prescription-list">
            {visit.prescriptions.map((item) => (
              <PrescriptionCard
                item={item}
                key={item.id}
                onProcess={(payload) => void processPrescription(item.id, payload)}
                saving={savingItem === item.id}
              />
            ))}
          </div>
        </section>
      ) : null}
    </>
  )
}

function PrescriptionCard({
  item,
  onProcess,
  saving,
}: {
  item: PharmacyPrescription
  onProcess: (payload: { status: 'dispensed' | 'unavailable' | 'declined'; quantity?: number; reason?: string }) => void
  saving: boolean
}) {
  const [quantity, setQuantity] = useState(String(Math.min(item.quantity, item.available_quantity)))
  const [partialReason, setPartialReason] = useState('')
  const [unavailableReason, setUnavailableReason] = useState('')
  const [declinedReason, setDeclinedReason] = useState('')
  const requestedQuantity = Number(quantity)
  const isPartial = requestedQuantity > 0 && requestedQuantity < item.quantity

  return (
    <article className="pharmacy-prescription">
      <div className="pharmacy-prescription__heading">
        <div><strong>{item.medicine_name}</strong><span>{item.manufacturer} · {item.dosage} · {item.frequency} · {item.duration}</span><span>{item.quantity} prescribed · {item.available_quantity} unexpired in stock</span>{item.instructions ? <small>{item.instructions}</small> : null}{item.status_reason ? <small className="pharmacy-reason">{item.status_reason}</small> : null}</div>
        <span className={`pharmacy-status-pill pharmacy-status-pill--${item.status}`}>{titleCase(item.status)}</span>
      </div>
      {item.status === 'pending' ? (
        <div className="pharmacy-prescription__actions">
          {item.available_quantity > 0 ? (
            <form className="pharmacy-dispense-form" onSubmit={(event) => {
              event.preventDefault()
              onProcess({ status: 'dispensed', quantity: requestedQuantity, ...(isPartial ? { reason: partialReason.trim() } : {}) })
            }}>
              <label className="pharmacy-quantity-field">Quantity to dispense
                <input max={Math.min(item.quantity, item.available_quantity)} min={1} onChange={(event) => setQuantity(event.target.value)} required type="number" value={quantity} />
              </label>
              {isPartial ? <Input label="Partial dispense reason" maxLength={500} onChange={(event) => setPartialReason(event.target.value)} required value={partialReason} /> : null}
              <Button disabled={saving || requestedQuantity <= 0 || requestedQuantity > item.available_quantity}>{saving ? 'Saving…' : 'Dispense FEFO'}</Button>
            </form>
          ) : <p className="pharmacy-inline-warning">No unexpired stock available for this medicine.</p>}
          {item.available_quantity === 0 ? (
            <form className="pharmacy-unavailable-form" onSubmit={(event) => {
              event.preventDefault()
              onProcess({ status: 'unavailable', reason: unavailableReason.trim() })
            }}>
              <Input label="Unavailable reason" maxLength={500} onChange={(event) => setUnavailableReason(event.target.value)} required value={unavailableReason} />
              <Button disabled={saving} size="small" variant="secondary">Mark unavailable</Button>
            </form>
          ) : null}
          <form className="pharmacy-unavailable-form" onSubmit={(event) => {
            event.preventDefault()
            onProcess({ status: 'declined', reason: declinedReason.trim() })
          }}>
            <Input label="Patient declined reason" maxLength={500} onChange={(event) => setDeclinedReason(event.target.value)} required value={declinedReason} />
            <Button disabled={saving} size="small" type="submit" variant="secondary">Mark declined</Button>
          </form>
        </div>
      ) : null}
    </article>
  )
}

type InventoryTab = 'medicines' | 'batches' | 'suppliers' | 'purchases' | 'adjustments'
const inventoryTabs: Array<{ id: InventoryTab; label: string }> = [
  { id: 'medicines', label: 'Medicines' },
  { id: 'batches', label: 'Batches' },
  { id: 'suppliers', label: 'Suppliers' },
  { id: 'purchases', label: 'Receive purchase' },
  { id: 'adjustments', label: 'Adjust stock' },
]

export function PharmacyInventoryPage() {
  const [tab, setTab] = useState<InventoryTab>('medicines')
  const [inventory, setInventory] = useState<InventoryItem[]>([])
  const [batches, setBatches] = useState<MedicineBatch[]>([])
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [purchases, setPurchases] = useState<Purchase[]>([])
  const [search, setSearch] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function loadInventory() {
    setLoading(true)
    setError('')
    try {
      const query = search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ''
      const [medicines, batchRows, supplierRows, purchaseRows] = await Promise.all([
        authenticatedApiRequest<InventoryItem[]>(`/pharmacy/inventory${query}`),
        authenticatedApiRequest<MedicineBatch[]>('/pharmacy/batches'),
        authenticatedApiRequest<Supplier[]>('/pharmacy/suppliers'),
        authenticatedApiRequest<Purchase[]>('/pharmacy/purchases'),
      ])
      setInventory(medicines)
      setBatches(batchRows)
      setSuppliers(supplierRows)
      setPurchases(purchaseRows)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load inventory.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void loadInventory() }, [search])

  async function completeAction(successMessage: string, operation: () => Promise<unknown>): Promise<boolean> {
    setError('')
    setNotice('')
    try {
      await operation()
      setNotice(successMessage)
      await loadInventory()
      return true
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'The pharmacy update could not be completed.')
      return false
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">STOCK MANAGEMENT</p><h1>Inventory</h1><p className="page-heading__subtitle">Manage medicine batches, suppliers, receipts, and stock corrections.</p></div>
        <span className="pharmacy-header-mark"><Boxes size={17} /> {inventory.length} medicines</span>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {notice ? <p className="auth-alert auth-alert--success" role="status">{notice}</p> : null}
      <section className="panel pharmacy-inventory-panel">
        <div aria-label="Inventory sections" className="pharmacy-tabs" role="tablist">
          {inventoryTabs.map((item) => (
            <button aria-selected={tab === item.id} className={tab === item.id ? 'pharmacy-tab pharmacy-tab--active' : 'pharmacy-tab'} key={item.id} onClick={() => setTab(item.id)} role="tab" type="button">{item.label}</button>
          ))}
        </div>
        {loading ? <p className="pharmacy-empty" aria-live="polite">Loading pharmacy records…</p> : null}
        {!loading && tab === 'medicines' ? (
          <>
            <div className="pharmacy-inventory-toolbar"><label className="pharmacy-search">Search medicines<input onChange={(event) => setSearch(event.target.value)} placeholder="Name or manufacturer" value={search} /></label></div>
            <div className="pharmacy-table-wrap"><table className="data-table">
              <thead><tr><th>Medicine</th><th>Manufacturer</th><th>On hand</th><th>Dispensable</th><th>Minimum</th><th>Next expiry</th><th>Alert</th></tr></thead>
              <tbody>{inventory.map((item) => <tr key={item.id}><td>{item.name}</td><td>{item.manufacturer || '—'}</td><td>{item.on_hand_quantity} {item.unit}</td><td>{item.available_quantity} {item.unit}</td><td>{item.min_stock}</td><td>{formatDate(item.nearest_expiry)}</td><td>{item.low_stock ? <span className="pharmacy-alert-tag pharmacy-alert-tag--low_stock">Low stock</span> : '—'}</td></tr>)}</tbody>
            </table></div>
            {!inventory.length ? <p className="pharmacy-empty">No active medicines found.</p> : null}
          </>
        ) : null}
        {!loading && tab === 'batches' ? (
          <div className="pharmacy-table-wrap"><table className="data-table">
            <thead><tr><th>Medicine / batch</th><th>Supplier</th><th>Expiry</th><th>Quantity</th><th>Purchase</th><th>Selling</th><th>State</th></tr></thead>
            <tbody>{batches.map((batch) => <tr key={batch.id}><td>{batch.medicine_name}<span className="pharmacy-table-subline">{batch.batch_no}</span></td><td>{batch.supplier_name ?? '—'}</td><td>{formatDate(batch.expiry_date)}</td><td>{batch.qty_available}</td><td>{formatCurrency(batch.purchase_price_paise)}</td><td>{formatCurrency(batch.selling_price_paise)}</td><td>{batch.expired ? <span className="pharmacy-alert-tag pharmacy-alert-tag--expired">Expired · blocked</span> : batch.expiring_soon ? <span className="pharmacy-alert-tag pharmacy-alert-tag--expiring">Near expiry</span> : 'Valid'}</td></tr>)}</tbody>
          </table></div>
        ) : null}
        {!loading && tab === 'suppliers' ? (
          <SupplierForm
            onCreate={(body) => completeAction('Supplier created.', () => authenticatedApiRequest<Supplier>('/pharmacy/suppliers', { method: 'POST', body }))}
            suppliers={suppliers}
          />
        ) : null}
        {!loading && tab === 'purchases' ? (
          <PurchaseForm
            medicines={inventory}
            onCreate={(body) => completeAction('Purchase received; batch quantities and stock history were updated.', () => authenticatedApiRequest('/pharmacy/purchases', { method: 'POST', body }))}
            purchases={purchases}
            suppliers={suppliers.filter((supplier) => supplier.is_active)}
          />
        ) : null}
        {!loading && tab === 'adjustments' ? (
          <StockAdjustmentForm
            batches={batches.filter((batch) => batch.qty_available > 0)}
            onAdjust={(body) => completeAction('Stock adjustment saved with its reason.', () => authenticatedApiRequest('/pharmacy/stock-adjustments', { method: 'POST', body }))}
          />
        ) : null}
      </section>
    </>
  )
}

function SupplierForm({
  onCreate,
  suppliers,
}: {
  onCreate: (body: { name: string; phone: string | null; email: string | null; address: string }) => Promise<boolean>
  suppliers: Supplier[]
}) {
  const [name, setName] = useState('')
  const [phone, setPhone] = useState('')
  const [email, setEmail] = useState('')
  const [address, setAddress] = useState('')
  return (
    <div className="pharmacy-form-section">
      <h2>Suppliers</h2>
      <form className="pharmacy-form-grid" onSubmit={async (event) => {
        event.preventDefault()
        if (!await onCreate({ name, phone: phone || null, email: email || null, address })) return
        setName('')
        setPhone('')
        setEmail('')
        setAddress('')
      }}>
        <Input label="Supplier name" maxLength={160} onChange={(event) => setName(event.target.value)} required value={name} />
        <Input label="Phone" maxLength={40} onChange={(event) => setPhone(event.target.value)} value={phone} />
        <Input label="Email" onChange={(event) => setEmail(event.target.value)} type="email" value={email} />
        <Input label="Address" maxLength={1000} onChange={(event) => setAddress(event.target.value)} value={address} />
        <Button type="submit">Add supplier</Button>
      </form>
      <div className="pharmacy-table-wrap"><table className="data-table">
        <thead><tr><th>Name</th><th>Phone</th><th>Email</th><th>Status</th></tr></thead>
        <tbody>{suppliers.map((supplier) => <tr key={supplier.id}><td>{supplier.name}</td><td>{supplier.phone || '—'}</td><td>{supplier.email || '—'}</td><td>{supplier.is_active ? 'Active' : 'Inactive'}</td></tr>)}</tbody>
      </table></div>
    </div>
  )
}

function PurchaseForm({
  medicines,
  onCreate,
  purchases,
  suppliers,
}: {
  medicines: InventoryItem[]
  onCreate: (body: object) => Promise<boolean>
  purchases: Purchase[]
  suppliers: Supplier[]
}) {
  const [supplierId, setSupplierId] = useState('')
  const [invoiceReference, setInvoiceReference] = useState('')
  const [medicineId, setMedicineId] = useState('')
  const [batchNo, setBatchNo] = useState('')
  const [expiryDate, setExpiryDate] = useState('')
  const [quantity, setQuantity] = useState('1')
  const [purchasePrice, setPurchasePrice] = useState('')
  const [sellingPrice, setSellingPrice] = useState('')
  const medicineOptions = medicines.map((medicine) => ({ value: medicine.id, label: `${medicine.name} · ${medicine.unit}` }))
  const supplierOptions = suppliers.map((supplier) => ({ value: supplier.id, label: supplier.name }))

  return (
    <div className="pharmacy-form-section">
      <h2>Receive a supplier purchase</h2>
      {!suppliers.length || !medicines.length ? <p className="pharmacy-inline-warning">Add an active supplier and medicine catalog records before receiving stock.</p> : null}
      <form className="pharmacy-form-grid" onSubmit={async (event) => {
        event.preventDefault()
        if (!await onCreate({
          supplier_id: supplierId,
          invoice_reference: invoiceReference,
          items: [{
            medicine_id: medicineId,
            batch_no: batchNo,
            expiry_date: expiryDate,
            quantity: Number(quantity),
            purchase_price_paise: Math.round(Number(purchasePrice) * 100),
            selling_price_paise: Math.round(Number(sellingPrice) * 100),
          }],
        })) return
        setInvoiceReference('')
        setBatchNo('')
      }}>
        <Select label="Supplier" onChange={(event) => setSupplierId(event.target.value)} options={supplierOptions} placeholder="Choose supplier" required value={supplierId} />
        <Input label="Supplier invoice reference" maxLength={120} onChange={(event) => setInvoiceReference(event.target.value)} required value={invoiceReference} />
        <Select label="Medicine" onChange={(event) => setMedicineId(event.target.value)} options={medicineOptions} placeholder="Choose medicine" required value={medicineId} />
        <Input label="Batch number" maxLength={80} onChange={(event) => setBatchNo(event.target.value)} required value={batchNo} />
        <Input label="Expiry date" min={new Date().toISOString().slice(0, 10)} onChange={(event) => setExpiryDate(event.target.value)} required type="date" value={expiryDate} />
        <Input label="Quantity received" min={1} onChange={(event) => setQuantity(event.target.value)} required type="number" value={quantity} />
        <Input label="Purchase price (₹ per unit)" min={0} onChange={(event) => setPurchasePrice(event.target.value)} required step="0.01" type="number" value={purchasePrice} />
        <Input label="Selling price (₹ per unit)" min={0} onChange={(event) => setSellingPrice(event.target.value)} required step="0.01" type="number" value={sellingPrice} />
        <Button disabled={!suppliers.length || !medicines.length} type="submit">Receive stock</Button>
      </form>
      <div className="pharmacy-table-wrap"><table className="data-table">
        <thead><tr><th>Invoice reference</th><th>Purchase ID</th><th>Lines</th></tr></thead>
        <tbody>{purchases.map((purchase) => <tr key={purchase.id}><td>{purchase.invoice_reference}</td><td>{purchase.id}</td><td>{purchase.item_count}</td></tr>)}</tbody>
      </table></div>
    </div>
  )
}

function StockAdjustmentForm({
  batches,
  onAdjust,
}: {
  batches: MedicineBatch[]
  onAdjust: (body: { batch_id: string; type: 'return' | 'damage' | 'expired'; quantity: number; reason: string }) => Promise<boolean>
}) {
  const [batchId, setBatchId] = useState('')
  const [type, setType] = useState<'return' | 'damage' | 'expired'>('damage')
  const [quantity, setQuantity] = useState('1')
  const [reason, setReason] = useState('')
  const selectableBatches = type === 'expired' ? batches.filter((batch) => batch.expired) : batches
  const options = selectableBatches.map((batch) => ({
    value: batch.id,
    label: `${batch.medicine_name} · ${batch.batch_no} · ${batch.qty_available} units · exp ${formatDate(batch.expiry_date)}`,
  }))
  return (
    <div className="pharmacy-form-section">
      <h2>Return or record wastage</h2>
      <p className="pharmacy-muted">Stock is reduced for supplier returns, damaged items, and expired batches. Every adjustment requires a reason.</p>
      <form className="pharmacy-form-grid" onSubmit={async (event) => {
        event.preventDefault()
        if (!await onAdjust({ batch_id: batchId, type, quantity: Number(quantity), reason })) return
        setReason('')
      }}>
        <Select label="Batch" onChange={(event) => setBatchId(event.target.value)} options={options} placeholder="Choose batch" required value={batchId} />
        <Select label="Adjustment type" onChange={(event) => {
          const value = event.target.value
          if (value === 'return' || value === 'damage' || value === 'expired') setType(value)
          setBatchId('')
        }} options={[
          { value: 'return', label: 'Return to supplier' },
          { value: 'damage', label: 'Damaged / wastage' },
          { value: 'expired', label: 'Expired' },
        ]} value={type} />
        <Input label="Quantity" max={selectableBatches.find((batch) => batch.id === batchId)?.qty_available} min={1} onChange={(event) => setQuantity(event.target.value)} required type="number" value={quantity} />
        <Input label="Reason" maxLength={500} onChange={(event) => setReason(event.target.value)} required value={reason} />
        <Button disabled={!selectableBatches.length} variant="danger" type="submit">Record adjustment</Button>
      </form>
      {!selectableBatches.length ? <p className="pharmacy-empty">{type === 'expired' ? 'No expired batches have stock to adjust.' : 'No batches have stock to adjust.'}</p> : null}
    </div>
  )
}

export function PharmacyHistoryPage() {
  const [movements, setMovements] = useState<StockMovement[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void authenticatedApiRequest<StockMovement[]>('/pharmacy/history')
      .then((result) => { if (active) setMovements(result) })
      .catch((requestError: unknown) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'Could not load stock history.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  return (
    <>
      <div className="page-heading"><div><p className="eyebrow">PHARMACY WORKSPACE</p><h1>Stock history</h1><p className="page-heading__subtitle">Purchases, dispensing, returns, damage, and expiry adjustments.</p></div></div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      <section className="panel pharmacy-history-panel">
        {loading ? <p className="pharmacy-empty" aria-live="polite">Loading stock history…</p> : null}
        {!loading && movements.length === 0 ? <p className="pharmacy-empty">No stock movements have been recorded.</p> : null}
        {movements.map((movement) => {
          const inbound = movement.movement_type === 'purchase'
          return (
            <article className="pharmacy-history-row" key={movement.id}>
              <span className={`pharmacy-history-icon${inbound ? ' pharmacy-history-icon--in' : ''}`}>{inbound ? <PackageCheck size={16} /> : <Boxes size={16} />}</span>
              <div className="pharmacy-history-details"><strong>{movement.medicine_name} · {movement.batch_no}</strong><span>{titleCase(movement.movement_type)}{movement.visit_code ? ` · Visit ${movement.visit_code}` : ''} · {formatDate(movement.created_at)}</span>{movement.reason ? <small>{movement.reason}</small> : null}</div>
              <strong className={inbound ? 'pharmacy-quantity-in' : 'pharmacy-quantity-out'}>{inbound ? '+' : '−'}{movement.quantity}</strong>
            </article>
          )
        })}
      </section>
    </>
  )
}
