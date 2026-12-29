import json
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import APIError
from app.core.security import AuthProfile, require_role
from app.schemas.billing import (
    BillingWorkItem,
    CheckoutOrder,
    InvoiceDetail,
    PaymentCompleted,
    PaymentVerificationRequest,
    ReceiptLink,
    RecordPaymentRequest,
)
from app.services.billing import calculate_invoice_total
from app.services.payments import (
    create_razorpay_order,
    fetch_razorpay_payment,
    payment_provider,
    verify_checkout_signature,
    verify_webhook_signature,
)
from app.services.receipts import render_receipt
from app.services.storage import (
    SIGNED_URL_TTL_SECONDS,
    create_signed_receipt_url,
    upload_receipt_pdf,
)

router = APIRouter(tags=["billing"])
reception_role = require_role("receptionist")
patient_role = require_role("patient")
reception_profile = Annotated[AuthProfile, Depends(reception_role)]
patient_profile = Annotated[AuthProfile, Depends(patient_role)]
database_session = Annotated[Session, Depends(get_db)]
INDIA_TIME = ZoneInfo("Asia/Kolkata")


def _next_invoice_no(db: Session, year: int) -> str:
    sequence = db.execute(
        text(
            """
            insert into public.counters (key, year, value)
            select 'invoice', :year,
                   coalesce(max(split_part(invoice_no, '-', 3)::bigint), 0) + 1
            from public.invoices
            where invoice_no like 'INV-' || cast(:year as text) || '-%'
            on conflict (key, year)
            do update set value = public.counters.value + 1
            returning value
            """
        ),
        {"year": year},
    ).scalar_one()
    if int(sequence) > 99_999:
        raise APIError(409, "INVOICE_NUMBER_EXHAUSTED", "Invoice numbers for this year are exhausted.")
    return f"INV-{year}-{int(sequence):05d}"


def _invoice_detail(db: Session, invoice_id: UUID) -> InvoiceDetail:
    invoice = db.execute(
        text(
            """
            select invoice.id, invoice.invoice_no, invoice.total_paise, invoice.status,
                   invoice.created_at, invoice.receipt_path,
                   visit.visit_code, patient.patient_code, patient.full_name as patient_name
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            join public.patients as patient on patient.id = visit.patient_id
            where invoice.id = :invoice_id
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if invoice is None:
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    charges = db.execute(
        text(
            """
            select description, qty, unit_price_paise,
                   qty::bigint * unit_price_paise::bigint as total_paise
            from public.charges
            where visit_id = (
                select visit_id from public.invoices where id = :invoice_id
            )
            order by created_at, id
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().all()
    payments = db.execute(
        text(
            """
            select id, method, amount_paise, reference, status, created_at
            from public.payments
            where invoice_id = :invoice_id
            order by created_at, id
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().all()
    return InvoiceDetail(
        id=invoice["id"],
        invoice_no=invoice["invoice_no"],
        visit_code=invoice["visit_code"],
        patient_code=invoice["patient_code"],
        patient_name=invoice["patient_name"],
        total_paise=invoice["total_paise"],
        status=invoice["status"],
        created_at=invoice["created_at"],
        charges=[dict(row) for row in charges],
        payments=[dict(row) for row in payments],
        receipt_available=invoice["receipt_path"] is not None,
    )


def _ensure_receipt(db: Session, invoice_id: UUID) -> str:
    invoice = db.execute(
        text(
            """
            select invoice.id, invoice.invoice_no, invoice.total_paise, invoice.status,
                   invoice.receipt_path, visit.visit_code, patient.id as patient_id,
                   patient.patient_code, patient.full_name as patient_name
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            join public.patients as patient on patient.id = visit.patient_id
            where invoice.id = :invoice_id
            for update of invoice
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if invoice is None:
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    if invoice["status"] != "paid":
        db.rollback()
        raise APIError(409, "INVOICE_NOT_PAID", "A receipt is available after payment is verified.")
    if invoice["receipt_path"]:
        path = str(invoice["receipt_path"])
        db.commit()
        return path
    payment = db.execute(
        text(
            """
            select method, reference, created_at
            from public.payments
            where invoice_id = :invoice_id and status = 'verified'
            order by created_at desc, id desc
            limit 1
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if payment is None:
        db.rollback()
        raise APIError(409, "VERIFIED_PAYMENT_NOT_FOUND", "No verified payment is available for this invoice.")
    charges = db.execute(
        text(
            """
            select description, qty, unit_price_paise
            from public.charges
            where visit_id = (select visit_id from public.invoices where id = :invoice_id)
            order by created_at, id
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().all()
    paid_at = payment["created_at"].astimezone(INDIA_TIME).strftime("%d %b %Y %I:%M %p IST")
    receipt_content = render_receipt(
        invoice_no=str(invoice["invoice_no"]),
        visit_code=str(invoice["visit_code"]),
        patient_code=str(invoice["patient_code"]),
        patient_name=str(invoice["patient_name"]),
        charges=[dict(row) for row in charges],
        total_paise=int(invoice["total_paise"]),
        method=str(payment["method"]),
        reference=str(payment["reference"]) if payment["reference"] else None,
        paid_at=paid_at,
    )
    path = f"{invoice['patient_code']}/{invoice_id}.pdf"
    upload_receipt_pdf(path, receipt_content)
    db.execute(
        text("update public.invoices set receipt_path = :receipt_path where id = :invoice_id"),
        {"receipt_path": path, "invoice_id": invoice_id},
    )
    db.commit()
    return path


def _payment_completed(db: Session, invoice_id: UUID) -> PaymentCompleted:
    path = _ensure_receipt(db, invoice_id)
    return PaymentCompleted(
        invoice=_invoice_detail(db, invoice_id),
        receipt=ReceiptLink(
            url=create_signed_receipt_url(path),
            expires_in_seconds=SIGNED_URL_TTL_SECONDS,
        ),
    )


def _lock_invoice(db: Session, invoice_id: UUID) -> dict[str, Any]:
    invoice = db.execute(
        text(
            """
            select invoice.id, invoice.invoice_no, invoice.visit_id, invoice.total_paise,
                   invoice.status, visit.patient_id
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            where invoice.id = :invoice_id
            for update of invoice, visit
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if invoice is None:
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    return dict(invoice)


def _mark_paid(db: Session, invoice: dict[str, Any], user_id: UUID | None) -> None:
    db.execute(
        text("update public.invoices set status = 'paid' where id = :invoice_id"),
        {"invoice_id": invoice["id"]},
    )
    db.execute(
        text("update public.visits set status = 'paid' where id = :visit_id"),
        {"visit_id": invoice["visit_id"]},
    )
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'invoice.payment_verified', 'invoice', :invoice_id)
            """
        ),
        {"user_id": user_id, "invoice_id": invoice["id"]},
    )


def _record_gateway_capture(
    db: Session,
    *,
    order_id: str,
    payment_id: str,
    amount_paise: int,
    currency: str,
) -> UUID:
    payment = db.execute(
        text(
            """
            select payment.id, payment.invoice_id, payment.amount_paise,
                   payment.status as payment_status, payment.razorpay_payment_id,
                   invoice.total_paise, invoice.status as invoice_status,
                   invoice.visit_id
            from public.payments as payment
            join public.invoices as invoice on invoice.id = payment.invoice_id
            where payment.razorpay_order_id = :order_id
            for update of invoice, payment
            """
        ),
        {"order_id": order_id},
    ).mappings().one_or_none()
    if payment is None:
        db.rollback()
        raise APIError(404, "PAYMENT_ORDER_NOT_FOUND", "Payment order not found.")
    invoice_id = payment["invoice_id"]
    if currency != "INR" or amount_paise != payment["amount_paise"] or amount_paise != payment["total_paise"]:
        db.rollback()
        raise APIError(409, "PAYMENT_AMOUNT_MISMATCH", "The captured payment does not match the invoice total.")
    if payment["payment_status"] == "verified":
        if payment["razorpay_payment_id"] == payment_id and payment["invoice_status"] == "paid":
            db.commit()
            return invoice_id
        db.rollback()
        raise APIError(409, "PAYMENT_ALREADY_PROCESSED", "This payment order has already been processed.")
    if payment["payment_status"] not in {"pending", "failed"} or payment["invoice_status"] != "unpaid":
        db.rollback()
        raise APIError(409, "INVOICE_NOT_PAYABLE", "This invoice is no longer awaiting payment.")
    try:
        db.execute(
            text(
                """
                update public.payments
                set status = 'verified', razorpay_payment_id = :payment_id
                where id = :payment_row_id and status = 'pending'
                """
            ),
            {"payment_id": payment_id, "payment_row_id": payment["id"]},
        )
    except IntegrityError as error:
        db.rollback()
        raise APIError(409, "PAYMENT_ALREADY_PROCESSED", "This Razorpay payment was already used.") from error
    _mark_paid(db, {**dict(payment), "id": payment["invoice_id"]}, None)
    db.commit()
    return invoice_id


def _record_mock_payment(db: Session, invoice_id: UUID, patient_id: UUID) -> UUID:
    invoice = _lock_invoice(db, invoice_id)
    if invoice["patient_id"] != patient_id:
        db.rollback()
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    if invoice["status"] == "paid":
        existing = db.execute(
            text(
                """
                select 1 from public.payments
                where invoice_id = :invoice_id and method = 'online'
                  and reference = 'Development mock checkout' and status = 'verified'
                """
            ),
            {"invoice_id": invoice_id},
        ).scalar_one_or_none()
        if existing:
            db.commit()
            return invoice_id
        db.rollback()
        raise APIError(409, "INVOICE_NOT_PAYABLE", "This invoice is no longer awaiting payment.")
    pending = db.execute(
        text(
            """
            select id, amount_paise from public.payments
            where invoice_id = :invoice_id and method = 'online'
              and status = 'pending' and razorpay_order_id like 'mock_order_%'
            for update
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if pending is None:
        db.rollback()
        raise APIError(409, "CHECKOUT_ORDER_REQUIRED", "Start online checkout before confirming a test payment.")
    if pending["amount_paise"] != invoice["total_paise"]:
        db.rollback()
        raise APIError(409, "PAYMENT_AMOUNT_MISMATCH", "The test checkout amount does not match the invoice total.")
    db.execute(
        text(
            """
            update public.payments
            set status = 'verified', reference = 'Development mock checkout'
            where id = :payment_id and status = 'pending'
            """
        ),
        {"payment_id": pending["id"]},
    )
    _mark_paid(db, invoice, None)
    db.commit()
    return invoice_id


@router.get("/reception/billing", response_model=list[BillingWorkItem])
def list_billing_work(
    _profile: reception_profile,
    db: database_session,
) -> list[BillingWorkItem]:
    _ = _profile
    rows = db.execute(
        text(
            """
            select visit.id as visit_id, visit.visit_code, patient.patient_code,
                   patient.full_name as patient_name, doctor_profile.full_name as doctor_name,
                   visit.status, invoice.id as invoice_id, invoice.invoice_no,
                   invoice.status as invoice_status,
                   coalesce(invoice.total_paise, sum(charge.qty::bigint * charge.unit_price_paise::bigint), 0)
                       as total_paise
            from public.visits as visit
            join public.patients as patient on patient.id = visit.patient_id
            join public.doctors as doctor on doctor.id = visit.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = doctor.user_id
            left join public.invoices as invoice on invoice.visit_id = visit.id
            left join public.charges as charge on charge.visit_id = visit.id
            where visit.status = 'ready_for_billing' or invoice.status = 'unpaid'
            group by visit.id, patient.patient_code, patient.full_name,
                     doctor_profile.full_name, invoice.id
            order by visit.visit_date desc, visit.token_no
            limit 100
            """
        )
    ).mappings().all()
    return [BillingWorkItem.model_validate(dict(row)) for row in rows]


@router.post("/reception/visits/{visit_id}/invoice", response_model=InvoiceDetail, status_code=201)
def create_invoice(
    visit_id: UUID,
    profile: reception_profile,
    db: database_session,
) -> InvoiceDetail:
    visit = db.execute(
        text(
            """
            select id, visit_code, status
            from public.visits
            where id = :visit_id
            for update
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one_or_none()
    if visit is None:
        raise APIError(404, "VISIT_NOT_FOUND", "Visit not found.")
    if visit["status"] != "ready_for_billing":
        db.rollback()
        raise APIError(409, "VISIT_NOT_READY_FOR_BILLING", "Complete the visit services before issuing an invoice.")
    if db.execute(
        text("select 1 from public.invoices where visit_id = :visit_id"),
        {"visit_id": visit_id},
    ).scalar_one_or_none():
        db.rollback()
        raise APIError(409, "INVOICE_ALREADY_EXISTS", "This visit already has an invoice.")
    charges = db.execute(
        text(
            """
            select qty, unit_price_paise
            from public.charges
            where visit_id = :visit_id
            for update
            """
        ),
        {"visit_id": visit_id},
    ).mappings().all()
    total_paise = calculate_invoice_total(charges)
    if not charges or total_paise <= 0:
        db.rollback()
        raise APIError(409, "NO_BILLABLE_CHARGES", "This visit has no positive billable charges.")
    if total_paise > 2_147_483_647:
        db.rollback()
        raise APIError(409, "INVOICE_TOTAL_TOO_LARGE", "The visit total exceeds the supported invoice amount.")
    invoice_id = uuid4()
    invoice_no = _next_invoice_no(db, datetime.now(INDIA_TIME).year)
    db.execute(
        text(
            """
            insert into public.invoices (id, invoice_no, visit_id, total_paise)
            values (:id, :invoice_no, :visit_id, :total_paise)
            """
        ),
        {
            "id": invoice_id,
            "invoice_no": invoice_no,
            "visit_id": visit_id,
            "total_paise": total_paise,
        },
    )
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'invoice.created', 'invoice', :invoice_id)
            """
        ),
        {"user_id": profile.id, "invoice_id": invoice_id},
    )
    db.commit()
    return _invoice_detail(db, invoice_id)


@router.get("/reception/invoices/{invoice_id}", response_model=InvoiceDetail)
def get_reception_invoice(
    invoice_id: UUID,
    _profile: reception_profile,
    db: database_session,
) -> InvoiceDetail:
    _ = _profile
    return _invoice_detail(db, invoice_id)


@router.post("/reception/invoices/{invoice_id}/payments", response_model=PaymentCompleted)
def record_reception_payment(
    invoice_id: UUID,
    payload: RecordPaymentRequest,
    profile: reception_profile,
    db: database_session,
) -> PaymentCompleted:
    invoice = _lock_invoice(db, invoice_id)
    if invoice["status"] != "unpaid":
        db.rollback()
        raise APIError(409, "INVOICE_NOT_PAYABLE", "This invoice is no longer awaiting payment.")
    if payload.amount_paise != invoice["total_paise"]:
        db.rollback()
        raise APIError(409, "PAYMENT_AMOUNT_MISMATCH", "The payment amount must exactly match the invoice total.")
    db.execute(
        text(
            """
            insert into public.payments (invoice_id, method, amount_paise, reference, status, recorded_by)
            values (:invoice_id, :method, :amount_paise, :reference, 'verified', :recorded_by)
            """
        ),
        {
            "invoice_id": invoice_id,
            "method": payload.method,
            "amount_paise": payload.amount_paise,
            "reference": payload.reference,
            "recorded_by": profile.id,
        },
    )
    _mark_paid(db, invoice, profile.id)
    db.commit()
    return _payment_completed(db, invoice_id)


@router.get("/reception/invoices/{invoice_id}/receipt-url", response_model=ReceiptLink)
def get_reception_receipt_url(
    invoice_id: UUID,
    _profile: reception_profile,
    db: database_session,
) -> ReceiptLink:
    _ = _profile
    path = _ensure_receipt(db, invoice_id)
    return ReceiptLink(url=create_signed_receipt_url(path), expires_in_seconds=SIGNED_URL_TTL_SECONDS)


@router.get("/me/invoices", response_model=list[InvoiceDetail])
def list_patient_invoices(
    profile: patient_profile,
    db: database_session,
) -> list[InvoiceDetail]:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    invoice_ids = db.execute(
        text(
            """
            select invoice.id
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            where visit.patient_id = :patient_id
            order by invoice.created_at desc
            """
        ),
        {"patient_id": profile.patient_id},
    ).scalars().all()
    return [_invoice_detail(db, invoice_id) for invoice_id in invoice_ids]


@router.get("/me/invoices/{invoice_id}", response_model=InvoiceDetail)
def get_patient_invoice(
    invoice_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> InvoiceDetail:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    allowed = db.execute(
        text(
            """
            select 1
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            where invoice.id = :invoice_id and visit.patient_id = :patient_id
            """
        ),
        {"invoice_id": invoice_id, "patient_id": profile.patient_id},
    ).scalar_one_or_none()
    if not allowed:
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    return _invoice_detail(db, invoice_id)


@router.get("/me/invoices/{invoice_id}/receipt-url", response_model=ReceiptLink)
def get_patient_receipt_url(
    invoice_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> ReceiptLink:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    allowed = db.execute(
        text(
            """
            select 1
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            where invoice.id = :invoice_id and visit.patient_id = :patient_id
            """
        ),
        {"invoice_id": invoice_id, "patient_id": profile.patient_id},
    ).scalar_one_or_none()
    if not allowed:
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    path = _ensure_receipt(db, invoice_id)
    return ReceiptLink(url=create_signed_receipt_url(path), expires_in_seconds=SIGNED_URL_TTL_SECONDS)


@router.post("/me/invoices/{invoice_id}/pay", response_model=CheckoutOrder)
def create_patient_checkout(
    invoice_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> CheckoutOrder:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    provider = payment_provider()
    invoice = db.execute(
        text(
            """
            select invoice.id, invoice.invoice_no, invoice.total_paise, invoice.status,
                   visit.patient_id
            from public.invoices as invoice
            join public.visits as visit on visit.id = invoice.visit_id
            where invoice.id = :invoice_id
            for update of invoice, visit
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if invoice is None or invoice["patient_id"] != profile.patient_id:
        db.rollback()
        raise APIError(404, "INVOICE_NOT_FOUND", "Invoice not found.")
    if invoice["status"] != "unpaid":
        db.rollback()
        raise APIError(409, "INVOICE_NOT_PAYABLE", "This invoice is no longer awaiting payment.")
    pending = db.execute(
        text(
            """
            select id, razorpay_order_id, status
            from public.payments
            where invoice_id = :invoice_id and method = 'online'
              and status in ('pending', 'failed')
            order by case when status = 'pending' then 0 else 1 end, created_at desc
            limit 1
            for update
            """
        ),
        {"invoice_id": invoice_id},
    ).mappings().one_or_none()
    if pending:
        pending_order_id = str(pending["razorpay_order_id"])
        pending_provider = "mock" if pending_order_id.startswith("mock_order_") else "razorpay"
        if pending_provider != provider:
            db.rollback()
            raise APIError(409, "PAYMENT_PROVIDER_CHANGED", "Restart checkout to use the configured payment provider.")
        if pending["status"] == "failed":
            db.execute(
                text("update public.payments set status = 'pending' where id = :payment_id and status = 'failed'"),
                {"payment_id": pending["id"]},
            )
        db.commit()
        return CheckoutOrder(
            provider=provider,
            order_id=pending_order_id,
            key_id=get_settings().razorpay_key_id if provider == "razorpay" else None,
            amount_paise=invoice["total_paise"],
            invoice_no=invoice["invoice_no"],
        )
    if provider == "mock":
        order_id = f"mock_order_{uuid4().hex}"
    else:
        order = create_razorpay_order(int(invoice["total_paise"]), str(invoice["invoice_no"]))
        order_id = order.id
    db.execute(
        text(
            """
            insert into public.payments (
                invoice_id, method, amount_paise, razorpay_order_id, status
            )
            values (:invoice_id, 'online', :amount_paise, :order_id, 'pending')
            """
        ),
        {
            "invoice_id": invoice_id,
            "amount_paise": invoice["total_paise"],
            "order_id": order_id,
        },
    )
    db.commit()
    return CheckoutOrder(
        provider=provider,
        order_id=order_id,
        key_id=get_settings().razorpay_key_id if provider == "razorpay" else None,
        amount_paise=invoice["total_paise"],
        invoice_no=invoice["invoice_no"],
    )


@router.post("/me/invoices/{invoice_id}/mock-pay", response_model=PaymentCompleted)
def complete_mock_checkout(
    invoice_id: UUID,
    profile: patient_profile,
    db: database_session,
) -> PaymentCompleted:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    if payment_provider() != "mock":
        raise APIError(404, "MOCK_PAYMENT_DISABLED", "Mock payment is not available.")
    paid_invoice_id = _record_mock_payment(db, invoice_id, profile.patient_id)
    return _payment_completed(db, paid_invoice_id)


@router.post("/payments/verify", response_model=PaymentCompleted)
def verify_patient_checkout(
    payload: PaymentVerificationRequest,
    profile: patient_profile,
    db: database_session,
) -> PaymentCompleted:
    if profile.patient_id is None:
        raise APIError(403, "PROFILE_INCOMPLETE", "Complete account verification before continuing.")
    if payment_provider() != "razorpay":
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay checkout is not enabled.")
    row = db.execute(
        text(
            """
            select payment.id, payment.status, payment.razorpay_payment_id,
                   invoice.id as invoice_id, invoice.total_paise,
                   visit.patient_id
            from public.payments as payment
            join public.invoices as invoice on invoice.id = payment.invoice_id
            join public.visits as visit on visit.id = invoice.visit_id
            where payment.razorpay_order_id = :order_id
            """
        ),
        {"order_id": payload.razorpay_order_id},
    ).mappings().one_or_none()
    if row is None or row["patient_id"] != profile.patient_id:
        raise APIError(404, "PAYMENT_ORDER_NOT_FOUND", "Payment order not found.")
    if not verify_checkout_signature(
        payload.razorpay_order_id,
        payload.razorpay_payment_id,
        payload.razorpay_signature,
    ):
        raise APIError(400, "PAYMENT_SIGNATURE_INVALID", "Razorpay returned an invalid payment signature.")
    if row["status"] == "verified" and row["razorpay_payment_id"] == payload.razorpay_payment_id:
        return _payment_completed(db, row["invoice_id"])
    gateway_payment = fetch_razorpay_payment(payload.razorpay_payment_id)
    if (
        gateway_payment.id != payload.razorpay_payment_id
        or gateway_payment.order_id != payload.razorpay_order_id
        or gateway_payment.amount != row["total_paise"]
        or gateway_payment.currency != "INR"
        or gateway_payment.status != "captured"
    ):
        raise APIError(409, "PAYMENT_NOT_CAPTURED", "Razorpay has not captured the full invoice payment.")
    invoice_id = _record_gateway_capture(
        db,
        order_id=payload.razorpay_order_id,
        payment_id=payload.razorpay_payment_id,
        amount_paise=gateway_payment.amount,
        currency=gateway_payment.currency,
    )
    return _payment_completed(db, invoice_id)


def _record_failed_gateway_payment(db: Session, order_id: str) -> None:
    payment = db.execute(
        text(
            """
            select id, status
            from public.payments
            where razorpay_order_id = :order_id
            for update
            """
        ),
        {"order_id": order_id},
    ).mappings().one_or_none()
    if payment is None:
        db.rollback()
        return
    if payment["status"] == "pending":
        db.execute(
            text("update public.payments set status = 'failed' where id = :payment_id"),
            {"payment_id": payment["id"]},
        )
    db.commit()


@router.post("/payments/razorpay/webhook")
async def razorpay_webhook(
    request: Request,
    db: database_session,
    signature: Annotated[str | None, Header(alias="X-Razorpay-Signature")] = None,
) -> dict[str, bool]:
    if payment_provider() != "razorpay":
        raise APIError(503, "PAYMENT_PROVIDER_UNAVAILABLE", "Razorpay webhooks are not enabled.")
    if not signature:
        raise APIError(400, "WEBHOOK_SIGNATURE_REQUIRED", "The Razorpay webhook signature is required.")
    body = await request.body()
    if not verify_webhook_signature(body, signature):
        raise APIError(400, "WEBHOOK_SIGNATURE_INVALID", "The Razorpay webhook signature is invalid.")
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as error:
        raise APIError(400, "WEBHOOK_PAYLOAD_INVALID", "The Razorpay webhook payload is invalid.") from error
    if not isinstance(payload, dict):
        raise APIError(400, "WEBHOOK_PAYLOAD_INVALID", "The Razorpay webhook payload is invalid.")
    event = payload.get("event")
    if event not in {"payment.failed", "payment.captured"}:
        return {"received": True}
    payload_section = payload.get("payload")
    payment_section = payload_section.get("payment") if isinstance(payload_section, dict) else None
    entity = payment_section.get("entity") if isinstance(payment_section, dict) else None
    if not isinstance(entity, dict):
        raise APIError(400, "WEBHOOK_PAYLOAD_INVALID", "The Razorpay webhook payment is invalid.")
    order_id = entity.get("order_id")
    payment_id = entity.get("id")
    if event == "payment.failed":
        if isinstance(order_id, str):
            _record_failed_gateway_payment(db, order_id)
        return {"received": True}
    amount = entity.get("amount")
    currency = entity.get("currency")
    if (
        not isinstance(order_id, str)
        or not isinstance(payment_id, str)
        or not isinstance(amount, int)
        or isinstance(amount, bool)
        or not isinstance(currency, str)
        or entity.get("status") != "captured"
    ):
        raise APIError(400, "WEBHOOK_PAYLOAD_INVALID", "The captured payment details are incomplete.")
    invoice_id = _record_gateway_capture(
        db,
        order_id=order_id,
        payment_id=payment_id,
        amount_paise=amount,
        currency=currency,
    )
    _ensure_receipt(db, invoice_id)
    return {"received": True}
