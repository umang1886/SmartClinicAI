import hashlib
import hmac
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from app.api.billing import _record_gateway_capture, get_patient_invoice
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.schemas.billing import PaymentVerificationRequest, RecordPaymentRequest
from app.services.billing import calculate_invoice_total
from app.services.payments import payment_provider, verify_checkout_signature, verify_webhook_signature
from app.services.receipts import render_receipt


class MappingResult:
    def __init__(self, row: dict[str, object] | None = None) -> None:
        self.row = row

    def mappings(self) -> "MappingResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row


class CapturedPaymentSession:
    def __init__(self) -> None:
        self.invoice_id = uuid4()
        self.visit_id = uuid4()
        self.payment_id = uuid4()
        self.status = "pending"
        self.invoice_status = "unpaid"
        self.gateway_payment_id: str | None = None
        self.payment_updates = 0
        self.commits = 0
        self.rollbacks = 0

    def execute(self, statement: object, parameters: dict[str, object] | None = None) -> MappingResult:
        query = str(statement)
        if "select payment.id, payment.invoice_id" in query:
            return MappingResult(
                {
                    "id": self.payment_id,
                    "invoice_id": self.invoice_id,
                    "amount_paise": 110_000,
                    "payment_status": self.status,
                    "razorpay_payment_id": self.gateway_payment_id,
                    "total_paise": 110_000,
                    "invoice_status": self.invoice_status,
                    "visit_id": self.visit_id,
                }
            )
        if "update public.payments" in query:
            assert parameters is not None
            self.status = "verified"
            self.gateway_payment_id = str(parameters["payment_id"])
            self.payment_updates += 1
        elif "update public.invoices" in query:
            self.invoice_status = "paid"
        return MappingResult()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class MissingInvoiceSession:
    def __init__(self) -> None:
        self.query = ""
        self.parameters: dict[str, object] | None = None

    def execute(self, statement: object, parameters: dict[str, object]) -> "MissingInvoiceSession":
        self.query = str(statement)
        self.parameters = parameters
        return self

    def scalar_one_or_none(self) -> None:
        return None


class BillingTests(unittest.TestCase):
    def test_invoice_total_matches_documented_example_using_paise(self) -> None:
        total = calculate_invoice_total(
            [
                {"qty": 1, "unit_price_paise": 50_000},
                {"qty": 1, "unit_price_paise": 30_000},
                {"qty": 1, "unit_price_paise": 10_000},
                {"qty": 2, "unit_price_paise": 10_000},
            ]
        )

        self.assertEqual(total, 110_000)

    def test_upi_payment_requires_a_trimmed_reference(self) -> None:
        with self.assertRaises(ValidationError):
            RecordPaymentRequest(method="upi", amount_paise=100)
        self.assertEqual(
            RecordPaymentRequest(method="upi", amount_paise=100, reference="  UPI-123  ").reference,
            "UPI-123",
        )

    def test_gateway_callback_rejects_non_gateway_ids_and_signature_shapes(self) -> None:
        with self.assertRaises(ValidationError):
            PaymentVerificationRequest(
                razorpay_order_id="../../orders",
                razorpay_payment_id="pay_test",
                razorpay_signature="a" * 64,
            )
        with self.assertRaises(ValidationError):
            PaymentVerificationRequest(
                razorpay_order_id="order_test",
                razorpay_payment_id="pay_test",
                razorpay_signature="not-a-signature",
            )

    def test_patient_invoice_lookup_cannot_cross_patient_boundaries(self) -> None:
        patient_id = uuid4()
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Test Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=patient_id,
        )
        db = MissingInvoiceSession()

        with self.assertRaises(APIError) as missing_invoice:
            get_patient_invoice(uuid4(), profile, db)  # type: ignore[arg-type]

        self.assertEqual(missing_invoice.exception.status_code, 404)
        self.assertIn("visit.patient_id = :patient_id", db.query)
        self.assertEqual(db.parameters["patient_id"], patient_id)  # type: ignore[index]

    def test_checkout_and_webhook_signatures_use_constant_secret_material(self) -> None:
        secret = "test-secret"
        order_id = "order_test"
        payment_id = "pay_test"
        checkout_signature = hmac.new(
            secret.encode(),
            f"{order_id}|{payment_id}".encode(),
            hashlib.sha256,
        ).hexdigest()
        body = b'{"event":"payment.captured"}'
        webhook_signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        settings = SimpleNamespace(
            razorpay_key_secret=secret,
            razorpay_webhook_secret=secret,
        )

        with patch("app.services.payments.get_settings", return_value=settings):
            self.assertTrue(verify_checkout_signature(order_id, payment_id, checkout_signature))
            self.assertFalse(verify_checkout_signature(order_id, payment_id, "invalid"))
            self.assertTrue(verify_webhook_signature(body, webhook_signature))
            self.assertFalse(verify_webhook_signature(body + b" ", webhook_signature))

    def test_mock_payments_are_rejected_outside_development_and_test(self) -> None:
        settings = SimpleNamespace(payment_provider="mock", app_env="production")

        with patch("app.services.payments.get_settings", return_value=settings):
            with self.assertRaises(APIError) as disabled:
                payment_provider()

        self.assertEqual(disabled.exception.status_code, 503)

    def test_repeated_gateway_capture_marks_invoice_paid_once(self) -> None:
        db = CapturedPaymentSession()

        first_invoice_id = _record_gateway_capture(
            db,  # type: ignore[arg-type]
            order_id="order_test",
            payment_id="pay_test",
            amount_paise=110_000,
            currency="INR",
        )
        second_invoice_id = _record_gateway_capture(
            db,  # type: ignore[arg-type]
            order_id="order_test",
            payment_id="pay_test",
            amount_paise=110_000,
            currency="INR",
        )

        self.assertEqual(first_invoice_id, db.invoice_id)
        self.assertEqual(second_invoice_id, db.invoice_id)
        self.assertEqual(db.payment_updates, 1)
        self.assertEqual(db.invoice_status, "paid")
        self.assertEqual(db.commits, 2)

    def test_gateway_can_capture_after_a_failed_attempt_on_the_same_order(self) -> None:
        db = CapturedPaymentSession()
        db.status = "failed"

        invoice_id = _record_gateway_capture(
            db,  # type: ignore[arg-type]
            order_id="order_test",
            payment_id="pay_retried",
            amount_paise=110_000,
            currency="INR",
        )

        self.assertEqual(invoice_id, db.invoice_id)
        self.assertEqual(db.status, "verified")
        self.assertEqual(db.invoice_status, "paid")

    def test_gateway_capture_rejects_amount_mismatch_before_marking_paid(self) -> None:
        db = CapturedPaymentSession()

        with self.assertRaises(APIError) as mismatch:
            _record_gateway_capture(
                db,  # type: ignore[arg-type]
                order_id="order_test",
                payment_id="pay_test",
                amount_paise=100,
                currency="INR",
            )

        self.assertEqual(mismatch.exception.status_code, 409)
        self.assertEqual(db.payment_updates, 0)
        self.assertEqual(db.invoice_status, "unpaid")
        self.assertEqual(db.rollbacks, 1)

    def test_receipt_generator_returns_a_pdf_for_the_itemized_total(self) -> None:
        pdf = render_receipt(
            invoice_no="INV-2026-00001",
            visit_code="VIS-2026-00001",
            patient_code="SC-2026-00001",
            patient_name="Test Patient",
            charges=[{"description": "Consultation", "qty": 1, "unit_price_paise": 50_000}],
            total_paise=50_000,
            method="cash",
            reference=None,
            paid_at="27 Dec 2026 10:00 UTC",
        )

        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 500)


if __name__ == "__main__":
    unittest.main()
