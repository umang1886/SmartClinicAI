import unittest
from datetime import date, datetime, timezone
from os import environ
from unittest.mock import patch
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.api.pharmacy import _require_pharmacy_grant, update_prescription_item
from app.api.verification import _require_matching_staff_role
from app.core.config import _pharmacy_near_expiry_days
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.schemas.laboratory import VerificationRequest
from app.schemas.pharmacy import PharmacyPrescriptionUpdate, PurchaseCreate, PurchaseItemInput
from app.services.pharmacy import StockBatch, allocate_fefo_batches


class MissingGrantResult:
    def mappings(self) -> "MissingGrantResult":
        return self

    def one_or_none(self) -> None:
        return None


class MissingGrantSession:
    def __init__(self) -> None:
        self.query = ""

    def execute(self, statement: object, _parameters: object) -> MissingGrantResult:
        _ = _parameters
        self.query = str(statement)
        return MissingGrantResult()


class PrescriptionActionResult:
    def __init__(
        self,
        row: dict[str, object] | None = None,
        rows: list[dict[str, object]] | None = None,
        scalar: object = None,
    ) -> None:
        self.row = row
        self.rows = rows or []
        self.scalar = scalar

    def mappings(self) -> "PrescriptionActionResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def all(self) -> list[dict[str, object]]:
        return self.rows

    def scalar_one_or_none(self) -> object:
        return self.scalar

    def scalar_one(self) -> object:
        return self.scalar


class PrescriptionDeclineSession:
    def __init__(self, visit_id: UUID, item_id: UUID) -> None:
        self.visit_id = visit_id
        self.item_id = item_id
        self.statements: list[str] = []
        self.parameters: list[object] = []

    def execute(self, statement: object, parameters: object = None) -> PrescriptionActionResult:
        _ = parameters
        query = str(statement)
        self.statements.append(query)
        self.parameters.append(parameters)
        if "select prescription.visit_id" in query:
            return PrescriptionActionResult({"visit_id": self.visit_id})
        if "select status from public.visits" in query:
            return PrescriptionActionResult({"status": "pharmacy_pending"})
        if "select 1 from public.invoices" in query:
            return PrescriptionActionResult(scalar=None)
        if "select item.id, item.medicine_id" in query:
            return PrescriptionActionResult(
                {
                    "id": self.item_id,
                    "medicine_id": uuid4(),
                    "quantity": 3,
                    "status": "pending",
                    "approved_at": datetime(2026, 12, 27, tzinfo=timezone.utc),
                    "medicine_name": "Test medicine",
                }
            )
        if "select current_date" in query:
            return PrescriptionActionResult(scalar=date(2026, 12, 27))
        if "select id, expiry_date, received_at" in query:
            return PrescriptionActionResult(rows=[])
        return PrescriptionActionResult()

    def commit(self) -> None:
        return

    def rollback(self) -> None:
        return


def stock_batch(
    batch_id: UUID,
    expiry_date: date,
    quantity: int,
    *,
    received_at: datetime | None = None,
    selling_price_paise: int = 1500,
) -> StockBatch:
    return StockBatch(
        id=batch_id,
        expiry_date=expiry_date,
        received_at=received_at or datetime(2026, 12, 1, tzinfo=timezone.utc),
        qty_available=quantity,
        selling_price_paise=selling_price_paise,
    )


class PharmacyTests(unittest.TestCase):
    def test_near_expiry_window_is_configurable_and_must_be_positive(self) -> None:
        with patch.dict(environ, {"PHARMACY_NEAR_EXPIRY_DAYS": "30"}):
            self.assertEqual(_pharmacy_near_expiry_days(), 30)
        with patch.dict(environ, {"PHARMACY_NEAR_EXPIRY_DAYS": "0"}):
            with self.assertRaisesRegex(ValueError, "positive integer"):
                _pharmacy_near_expiry_days()

    def test_fefo_allocation_splits_across_batches_and_skips_expired_stock(self) -> None:
        today = date(2026, 12, 27)
        first = stock_batch(uuid4(), date(2027, 1, 15), 2, selling_price_paise=1300)
        second = stock_batch(uuid4(), date(2027, 2, 1), 4, selling_price_paise=1500)
        expired = stock_batch(uuid4(), date(2026, 12, 26), 20)
        later = stock_batch(uuid4(), date(2027, 5, 1), 10)

        allocations = allocate_fefo_batches(5, [later, expired, second, first], today)

        self.assertEqual(
            [(allocation.batch_id, allocation.quantity, allocation.unit_price_paise) for allocation in allocations],
            [(first.id, 2, 1300), (second.id, 3, 1500)],
        )

    def test_fefo_rejects_insufficient_unexpired_stock(self) -> None:
        with self.assertRaises(APIError) as insufficient:
            allocate_fefo_batches(
                3,
                [stock_batch(uuid4(), date(2027, 1, 15), 2)],
                date(2026, 12, 27),
            )
        self.assertEqual(insufficient.exception.status_code, 409)

    def test_pharmacy_otp_requires_a_pharmacist_role(self) -> None:
        lab_profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )

        with self.assertRaises(APIError) as denied:
            _require_matching_staff_role(lab_profile, "pharmacy")

        self.assertEqual(denied.exception.status_code, 403)
        self.assertEqual(
            VerificationRequest(patient_code="SC-2026-00124", purpose="pharmacy").purpose,
            "pharmacy",
        )

    def test_pharmacy_visit_requires_current_staff_grant(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="pharmacist",
            full_name="Pharmacist",
            email="pharmacy@example.com",
            is_active=True,
        )
        db = MissingGrantSession()

        with self.assertRaises(APIError) as missing_grant:
            _require_pharmacy_grant(db, profile, uuid4())

        self.assertEqual(missing_grant.exception.status_code, 403)
        self.assertIn("purpose = 'pharmacy'", db.query)
        self.assertIn("expires_at > now()", db.query)

    def test_unavailable_requires_reason_and_dispense_quantity(self) -> None:
        with self.assertRaises(ValidationError):
            PharmacyPrescriptionUpdate(status="unavailable")
        with self.assertRaises(ValidationError):
            PharmacyPrescriptionUpdate(status="dispensed")
        with self.assertRaises(ValidationError):
            PharmacyPrescriptionUpdate(status="declined")
        self.assertEqual(
            PharmacyPrescriptionUpdate(status="unavailable", reason="No valid stock").reason,
            "No valid stock",
        )
        self.assertEqual(
            PharmacyPrescriptionUpdate(status="declined", reason="Patient declined").status,
            "declined",
        )

    def test_declined_medicine_is_not_added_as_a_charge(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="pharmacist",
            full_name="Pharmacist",
            email="pharmacy@example.com",
            is_active=True,
        )
        db = PrescriptionDeclineSession(uuid4(), uuid4())

        with (
            patch("app.api.pharmacy._require_pharmacy_grant"),
            patch("app.api.pharmacy.recompute_visit_status"),
            patch("app.api.pharmacy._pharmacy_visit_response", return_value=None),
        ):
            update_prescription_item(
                db.item_id,
                PharmacyPrescriptionUpdate(status="declined", reason="Patient declined"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertTrue(any("update public.prescription_items" in query for query in db.statements))
        self.assertFalse(any("insert into public.charges" in query for query in db.statements))

    def test_purchase_rejects_duplicate_batch_lines(self) -> None:
        medicine_id = uuid4()
        item = PurchaseItemInput(
            medicine_id=medicine_id,
            batch_no="B-12",
            expiry_date=date(2027, 2, 1),
            quantity=3,
            purchase_price_paise=400,
            selling_price_paise=700,
        )
        with self.assertRaises(ValidationError):
            PurchaseCreate(
                supplier_id=uuid4(),
                invoice_reference="INV-1",
                items=[item, item],
            )


if __name__ == "__main__":
    unittest.main()
