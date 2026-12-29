import { useEffect, useState } from 'react'
import { FileText, Receipt } from 'lucide-react'
import { Button } from '../components/ui/Button'
import { EmptyState } from '../components/ui/EmptyState'
import { Select } from '../components/ui/Select'
import { authenticatedApiRequest } from '../lib/api'

type BillingWorkItem = {
  visit_id: string
  visit_code: string
  patient_code: string
  patient_name: string
  doctor_name: string
  status: string
  total_paise: number
  invoice_id: string | null
  invoice_no: string | null
  invoice_status: 'unpaid' | 'paid' | 'void' | null
}

type InvoiceCharge = {
  description: string
  qty: number
  unit_price_paise: number
  total_paise: number
}

type InvoicePayment = {
  id: string
  method: 'cash' | 'upi' | 'online'
  amount_paise: number
  reference: string | null
  status: 'pending' | 'verified' | 'failed'
  created_at: string
}

type InvoiceDetail = {
  id: string
  invoice_no: string
  visit_code: string
  patient_code: string
  patient_name: string
  total_paise: number
  status: 'unpaid' | 'paid' | 'void'
  created_at: string
  charges: InvoiceCharge[]
  payments: InvoicePayment[]
  receipt_available: boolean
}

type ReceiptLink = { url: string; expires_in_seconds: number }
type PaymentCompleted = { invoice: InvoiceDetail; receipt: ReceiptLink }
type CheckoutOrder = {
  provider: 'mock' | 'razorpay'
  order_id: string
  key_id: string | null
  amount_paise: number
  currency: 'INR'
  invoice_no: string
}

type RazorpayResult = {
  razorpay_order_id: string
  razorpay_payment_id: string
  razorpay_signature: string
}

type RazorpayOptions = {
  key: string
  amount: number
  currency: string
  name: string
  description: string
  order_id: string
  handler: (result: RazorpayResult) => void
  modal: { ondismiss: () => void }
}

type RazorpayInstance = {
  open: () => void
  on: (event: 'payment.failed', handler: (result: { error?: { description?: string } }) => void) => void
}

type RazorpayConstructor = new (options: RazorpayOptions) => RazorpayInstance
type RazorpayWindow = Window & { Razorpay?: RazorpayConstructor }

let razorpayScriptLoad: Promise<void> | null = null

function loadRazorpayScript(): Promise<void> {
  const existing = document.querySelector<HTMLScriptElement>('script[src="https://checkout.razorpay.com/v1/checkout.js"]')
  if (existing?.dataset.loaded === 'true') return Promise.resolve()
  if (razorpayScriptLoad) return razorpayScriptLoad
  razorpayScriptLoad = new Promise((resolve, reject) => {
    const script = existing ?? document.createElement('script')
    script.src = 'https://checkout.razorpay.com/v1/checkout.js'
    script.async = true
    script.onload = () => {
      script.dataset.loaded = 'true'
      resolve()
    }
    script.onerror = () => {
      script.remove()
      razorpayScriptLoad = null
      reject(new Error('Razorpay checkout could not be loaded. Check your connection and try again.'))
    }
    if (!existing) document.body.appendChild(script)
  })
  return razorpayScriptLoad
}

function formatMoney(paise: number): string {
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(paise / 100)
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium' }).format(new Date(value))
}

async function openReceipt(path: string): Promise<void> {
  const signed = await authenticatedApiRequest<ReceiptLink>(path)
  window.location.assign(signed.url)
}

export function ReceptionBillingPage() {
  const [items, setItems] = useState<BillingWorkItem[]>([])
  const [selected, setSelected] = useState<InvoiceDetail | null>(null)
  const [method, setMethod] = useState<'cash' | 'upi'>('cash')
  const [reference, setReference] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function loadBilling() {
    setLoading(true)
    setError('')
    try {
      setItems(await authenticatedApiRequest<BillingWorkItem[]>('/reception/billing'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load billing visits.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void loadBilling() }, [])

  async function selectInvoice(item: BillingWorkItem) {
    setSaving(true)
    setError('')
    setMessage('')
    try {
      if (item.invoice_id) {
        setSelected(await authenticatedApiRequest<InvoiceDetail>(`/reception/invoices/${item.invoice_id}`))
      } else {
        setSelected(await authenticatedApiRequest<InvoiceDetail>(`/reception/visits/${item.visit_id}/invoice`, { method: 'POST' }))
        await loadBilling()
      }
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not open this invoice.')
    } finally {
      setSaving(false)
    }
  }

  async function recordPayment() {
    if (!selected) return
    setSaving(true)
    setError('')
    setMessage('')
    try {
      const completed = await authenticatedApiRequest<PaymentCompleted>(`/reception/invoices/${selected.id}/payments`, {
        method: 'POST',
        body: {
          method,
          amount_paise: selected.total_paise,
          reference: method === 'upi' ? reference : null,
        },
      })
      setSelected(completed.invoice)
      setMessage(`Payment recorded for ${completed.invoice.invoice_no}. The receipt is ready.`)
      setReference('')
      await loadBilling()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not record this payment.')
    } finally {
      setSaving(false)
    }
  }

  async function downloadReceipt() {
    if (!selected) return
    setSaving(true)
    setError('')
    try {
      await openReceipt(`/reception/invoices/${selected.id}/receipt-url`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not open the receipt.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="page-heading">
        <div><p className="eyebrow">RECEPTIONIST / ADMIN</p><h1>Billing</h1><p className="page-heading__subtitle">Review completed visits, issue one final invoice, and record cash or UPI payment.</p></div>
        <Button onClick={() => void loadBilling()} type="button" variant="secondary">Refresh</Button>
      </div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {message ? <p className="auth-alert auth-alert--success" role="status">{message}</p> : null}
      <section className="panel billing-panel">
        <div className="panel__header"><div><h2>Ready for billing</h2><p className="panel__subheading">Only visits with completed services can be invoiced.</p></div></div>
        {loading ? <p className="patient-state" aria-live="polite">Loading visits…</p> : null}
        {!loading && items.length === 0 ? <EmptyState description="Completed visits awaiting an invoice will appear here." title="No visits to bill" /> : null}
        {!loading && items.length > 0 ? (
          <div className="table-scroll">
            <table className="data-table">
              <thead><tr><th>Patient / visit</th><th>Doctor</th><th>Status</th><th className="text-right">Total</th><th>Action</th></tr></thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.visit_id}>
                    <td><strong>{item.patient_name}</strong><br /><span className="billing-muted">{item.patient_code} · {item.visit_code}</span></td>
                    <td>{item.doctor_name}</td>
                    <td>{item.invoice_status ? `Invoice ${item.invoice_status}` : 'Ready'}</td>
                    <td className="text-right">{formatMoney(item.total_paise)}</td>
                    <td><Button disabled={saving} onClick={() => void selectInvoice(item)} size="small" type="button" variant="secondary">{item.invoice_id ? 'View invoice' : 'Create invoice'}</Button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>
      {selected ? (
        <section className="panel billing-invoice">
          <div className="panel__header">
            <div><h2>{selected.invoice_no}</h2><p className="panel__subheading">{selected.patient_name} · {selected.patient_code} · Visit {selected.visit_code} · Issued {formatDate(selected.created_at)}</p></div>
            <span className={`appointment-status appointment-status--${selected.status === 'paid' ? 'completed' : 'waiting'}`}>{selected.status}</span>
          </div>
          <div className="billing-lines">
            {selected.charges.map((charge, index) => (
              <div className="billing-line" key={`${charge.description}-${index}`}>
                <span>{charge.description} × {charge.qty}</span><strong>{formatMoney(charge.total_paise)}</strong>
              </div>
            ))}
            <div className="billing-line billing-line--total"><strong>Total due</strong><strong>{formatMoney(selected.total_paise)}</strong></div>
          </div>
          {selected.status === 'unpaid' ? (
            <div className="billing-payment-form">
              <Select
                label="Payment method"
                name="payment_method"
                onChange={(event) => setMethod(event.target.value as 'cash' | 'upi')}
                options={[{ value: 'cash', label: 'Cash' }, { value: 'upi', label: 'UPI' }]}
                value={method}
              />
              {method === 'upi' ? (
                <label className="billing-reference">UPI transaction reference
                  <input maxLength={160} onChange={(event) => setReference(event.target.value)} required value={reference} />
                </label>
              ) : null}
              <Button disabled={saving || (method === 'upi' && !reference.trim())} onClick={() => void recordPayment()} type="button">
                {saving ? 'Recording…' : `Record ${method.toUpperCase()} payment`}
              </Button>
            </div>
          ) : (
            <div className="billing-payment-form">
              <Button disabled={saving} onClick={() => void downloadReceipt()} type="button" variant="secondary">
                <Receipt aria-hidden="true" size={15} /> {saving ? 'Opening…' : 'Download receipt'}
              </Button>
            </div>
          )}
          {selected.payments.length > 0 ? (
            <div className="billing-payment-history">
              <h3>Payment history</h3>
              {selected.payments.map((payment) => (
                <p key={payment.id}>{payment.method.toUpperCase()} · {payment.status} · {formatMoney(payment.amount_paise)}{payment.reference ? ` · Ref ${payment.reference}` : ''}</p>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
    </>
  )
}

export function PatientBillsPage() {
  const [invoices, setInvoices] = useState<InvoiceDetail[]>([])
  const [loading, setLoading] = useState(true)
  const [paying, setPaying] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function loadInvoices() {
    setLoading(true)
    setError('')
    try {
      setInvoices(await authenticatedApiRequest<InvoiceDetail[]>('/me/invoices'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load your bills.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { void loadInvoices() }, [])

  async function payOnline(invoice: InvoiceDetail) {
    setPaying(invoice.id)
    setError('')
    setMessage('')
    try {
      const order = await authenticatedApiRequest<CheckoutOrder>(`/me/invoices/${invoice.id}/pay`, { method: 'POST' })
      if (order.provider === 'mock') {
        const completed = await authenticatedApiRequest<PaymentCompleted>(`/me/invoices/${invoice.id}/mock-pay`, { method: 'POST' })
        setMessage(`Test payment completed for ${completed.invoice.invoice_no}.`)
        await loadInvoices()
        setPaying('')
        return
      }
      if (!order.key_id) throw new Error('Razorpay checkout is missing its public key.')
      await loadRazorpayScript()
      const Razorpay = (window as RazorpayWindow).Razorpay
      if (!Razorpay) throw new Error('Razorpay checkout did not initialize.')
      const checkout = new Razorpay({
        key: order.key_id,
        amount: order.amount_paise,
        currency: order.currency,
        name: 'SmartClinic',
        description: `Invoice ${order.invoice_no}`,
        order_id: order.order_id,
        handler: (result) => {
          void authenticatedApiRequest<PaymentCompleted>('/payments/verify', {
            method: 'POST',
            body: result,
          })
            .then((completed) => {
              setMessage(`Payment verified for ${completed.invoice.invoice_no}. Your receipt is ready.`)
              window.location.assign(completed.receipt.url)
              void loadInvoices()
            })
            .catch((requestError: unknown) => {
              setError(requestError instanceof Error ? requestError.message : 'Payment verification is still pending. Refresh your bills shortly.')
            })
            .finally(() => setPaying(''))
        },
        modal: { ondismiss: () => setPaying('') },
      })
      checkout.on('payment.failed', (result) => {
        setError(result.error?.description ?? 'The payment was not completed. You can try again.')
        setPaying('')
      })
      checkout.open()
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not start online payment.')
      setPaying('')
    }
  }

  async function receipt(invoiceId: string) {
    setPaying(invoiceId)
    setError('')
    try {
      await openReceipt(`/me/invoices/${invoiceId}/receipt-url`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not open this receipt.')
    } finally {
      setPaying('')
    }
  }

  return (
    <section className="panel patient-bills-panel">
      <div className="patient-page-heading"><div><h2>Bills and payments</h2><p>Your visit invoices, payment status, and private receipts.</p></div></div>
      {error ? <p className="auth-alert auth-alert--error" role="alert">{error}</p> : null}
      {message ? <p className="auth-alert auth-alert--success" role="status">{message}</p> : null}
      {loading ? <p className="patient-state" aria-live="polite">Loading bills…</p> : null}
      {!loading && invoices.length === 0 ? <EmptyState description="Your final invoices will appear here after the receptionist reviews completed visit services." title="No bills yet" /> : null}
      {!loading && invoices.length > 0 ? (
        <div className="patient-bill-list">
          {invoices.map((invoice) => (
            <article className="patient-bill-card" key={invoice.id}>
              <div className="patient-bill-card__header">
                <div><strong><FileText aria-hidden="true" size={15} /> {invoice.invoice_no}</strong><span>Visit {invoice.visit_code} · {formatDate(invoice.created_at)}</span></div>
                <span className={`appointment-status appointment-status--${invoice.status === 'paid' ? 'completed' : 'waiting'}`}>{invoice.status}</span>
              </div>
              <div className="patient-bill-lines">
                {invoice.charges.map((charge, index) => (
                  <p key={`${charge.description}-${index}`}><span>{charge.description} × {charge.qty}</span><span>{formatMoney(charge.total_paise)}</span></p>
                ))}
                <p className="patient-bill-total"><strong>Total</strong><strong>{formatMoney(invoice.total_paise)}</strong></p>
              </div>
              {invoice.payments.map((payment) => (
                <p className="billing-muted" key={payment.id}>
                  {payment.method.toUpperCase()} · {payment.status}{payment.reference ? ` · Ref ${payment.reference}` : ''}
                </p>
              ))}
              <div className="patient-bill-actions">
                {invoice.status === 'unpaid' ? (
                  <Button disabled={paying === invoice.id} onClick={() => void payOnline(invoice)} type="button">
                    {paying === invoice.id ? 'Starting checkout…' : 'Pay online'}
                  </Button>
                ) : invoice.status === 'paid' ? (
                  <Button disabled={paying === invoice.id} onClick={() => void receipt(invoice.id)} type="button" variant="secondary">
                    <Receipt aria-hidden="true" size={15} /> {paying === invoice.id ? 'Opening…' : 'View receipt'}
                  </Button>
                ) : <span className="billing-muted">This invoice was voided.</span>}
              </div>
            </article>
          ))}
        </div>
      ) : null}
    </section>
  )
}
