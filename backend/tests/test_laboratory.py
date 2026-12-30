import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from app.api.laboratory import (
    _require_visit_grant,
    _require_visit_access,
    get_lab_dashboard,
    get_lab_report_download_url,
    get_lab_worklist,
    list_recent_lab_reports,
    update_lab_order_status,
)
from app.api.patient import get_patient_report_download_url, list_patient_verification_codes
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.schemas.laboratory import LabOrderStatusUpdate, VerificationRequest
from app.services.laboratory import (
    derive_portal_verification_code,
    hash_verification_code,
    mask_phone,
    validate_lab_report_pdf,
    verification_code_matches,
)


class MappingResult:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row

    def mappings(self) -> "MappingResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def one(self) -> dict[str, object]:
        if self.row is None:
            raise AssertionError("Expected one mapping row.")
        return self.row


class RowsResult:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def mappings(self) -> "RowsResult":
        return self

    def all(self) -> list[dict[str, object]]:
        return self.rows


class PatientVerificationCodeSession:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.query = ""
        self.parameters: object = None

    def execute(self, statement: object, parameters: object) -> RowsResult:
        self.query = str(statement)
        self.parameters = parameters
        return RowsResult(self.rows)


class GrantSession:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row
        self.query = ""
        self.parameters: object = None

    def execute(self, statement: object, parameters: object) -> MappingResult:
        self.query = str(statement)
        self.parameters = parameters
        return MappingResult(self.row)


class OrderedOrderSession(GrantSession):
    def __init__(self, order_id: object, visit_id: object) -> None:
        super().__init__(None)
        self.order_id = order_id
        self.visit_id = visit_id

    def execute(self, statement: object, parameters: object = None) -> MappingResult:
        if "select id, visit_id, status from public.lab_order_items" in str(statement):
            return MappingResult({"id": self.order_id, "visit_id": self.visit_id, "status": "ordered"})
        return super().execute(statement, parameters)


class ProgressedVisitSession:
    def __init__(self, status: str, patient_id: object, visit_id: object) -> None:
        self.status = status
        self.patient_id = patient_id
        self.visit_id = visit_id
        self.queries: list[str] = []

    def execute(self, statement: object, _parameters: object = None) -> MappingResult:
        _ = _parameters
        query = str(statement)
        self.queries.append(query)
        if "public.verification_grants" in query:
            return MappingResult(None)
        if "from public.visits as visit" in query and self.status in {
            "sample_collected",
            "in_progress",
            "completed",
        }:
            return MappingResult({"visit_id": self.visit_id, "patient_id": self.patient_id})
        return MappingResult(None)


class DashboardSession:
    def __init__(self) -> None:
        self.query = ""
        self.parameters: object = None

    def execute(self, statement: object, parameters: object = None) -> MappingResult:
        self.query = str(statement)
        self.parameters = parameters
        return MappingResult(
            {
                "new_orders": 2,
                "pending_samples": 1,
                "in_progress": 3,
                "reports_awaiting_upload": 4,
                "completed_today": 5,
            }
        )


class HistoricalReportsSession:
    def __init__(self, rows: list[dict[str, object]], download_row: dict[str, object] | None = None) -> None:
        self.rows = rows
        self.download_row = download_row
        self.query = ""
        self.parameters: object = None

    def execute(self, statement: object, parameters: object = None) -> object:
        self.query = str(statement)
        self.parameters = parameters
        if "select report.file_path" in self.query:
            return MappingResult(self.download_row)
        return RowsResult(self.rows)


class WorklistSession:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.query = ""
        self.parameters: object = None

    def execute(self, statement: object, parameters: object = None) -> RowsResult:
        self.query = str(statement)
        self.parameters = parameters
        return RowsResult(self.rows)


class LabStatusResult:
    def __init__(self, row: dict[str, object] | None = None, scalar: object = None) -> None:
        self.row = row
        self.scalar = scalar

    def mappings(self) -> "LabStatusResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def scalar_one_or_none(self) -> object:
        return self.scalar


class DeclinedLabOrderSession:
    def __init__(self, visit_id: object, order_id: object) -> None:
        self.visit_id = visit_id
        self.order_id = order_id
        self.statements: list[str] = []

    def execute(self, statement: object, _parameters: object = None) -> LabStatusResult:
        _ = _parameters
        query = str(statement)
        self.statements.append(query)
        if "select id, visit_id, status from public.lab_order_items" in query:
            return LabStatusResult({"id": self.order_id, "visit_id": self.visit_id, "status": "in_progress"})
        if "select id, visit_id, status, price_paise" in query:
            return LabStatusResult(
                {
                    "id": self.order_id,
                    "visit_id": self.visit_id,
                    "status": "in_progress",
                    "price_paise": 10_000,
                }
            )
        if "select status from public.visits" in query:
            return LabStatusResult({"status": "lab_pending"})
        if "select 1 from public.invoices" in query:
            return LabStatusResult(scalar=None)
        return LabStatusResult()

    def commit(self) -> None:
        return


class LaboratoryTests(unittest.TestCase):
    def test_verification_hash_is_bound_to_challenge_and_uses_constant_comparison(self) -> None:
        challenge_id = uuid4()
        other_challenge_id = uuid4()
        code = "012345"
        pepper = "test-pepper"
        digest = hash_verification_code(challenge_id, code, pepper)

        self.assertTrue(verification_code_matches(challenge_id, code, pepper, digest))
        self.assertFalse(verification_code_matches(other_challenge_id, code, pepper, digest))
        self.assertFalse(verification_code_matches(challenge_id, "999999", pepper, digest))

    def test_portal_code_is_reproducible_without_storing_plaintext(self) -> None:
        challenge_id = uuid4()
        pepper = "test-pepper"

        code = derive_portal_verification_code(challenge_id, pepper)
        digest = hash_verification_code(challenge_id, code, pepper)

        self.assertRegex(code, r"^\d{6}$")
        self.assertEqual(code, derive_portal_verification_code(challenge_id, pepper))
        self.assertTrue(verification_code_matches(challenge_id, code, pepper, digest))

    def test_patient_portal_only_lists_codes_for_authenticated_patient(self) -> None:
        patient_id = uuid4()
        challenge_id = uuid4()
        pepper = "service-role-test-key"
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        db = PatientVerificationCodeSession(
            [{"id": challenge_id, "purpose": "lab", "expires_at": expires_at}],
        )
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=patient_id,
        )

        with patch(
            "app.api.patient.get_settings",
            return_value=SimpleNamespace(
                supabase_service_role_key=pepper,
                verification_otp_channel="patient_portal",
            ),
        ):
            codes = list_patient_verification_codes(profile, db)  # type: ignore[arg-type]

        self.assertIn("where patient_id = :patient_id", db.query)
        self.assertEqual(db.parameters, {"patient_id": patient_id})
        self.assertEqual(len(codes), 1)
        self.assertEqual(codes[0].id, challenge_id)
        self.assertEqual(codes[0].purpose, "lab")
        self.assertEqual(codes[0].code, derive_portal_verification_code(challenge_id, pepper))
        self.assertEqual(codes[0].expires_at, expires_at)

    def test_phone_mask_keeps_only_country_prefix_and_last_four_digits(self) -> None:
        self.assertEqual(mask_phone("+919876543210"), "+91******3210")
        self.assertEqual(mask_phone("1234"), "****")

    def test_pdf_validation_checks_type_signature_and_size(self) -> None:
        validate_lab_report_pdf(b"%PDF-1.7\nreport", "application/pdf")

        with self.assertRaises(APIError) as invalid_type:
            validate_lab_report_pdf(b"%PDF-1.7\nreport", "text/plain")
        self.assertEqual(invalid_type.exception.status_code, 415)

        with self.assertRaises(APIError) as invalid_signature:
            validate_lab_report_pdf(b"not a pdf", "application/pdf")
        self.assertEqual(invalid_signature.exception.status_code, 422)

        with self.assertRaises(APIError) as oversized:
            validate_lab_report_pdf(b"x" * (10 * 1024 * 1024 + 1), "application/pdf")
        self.assertEqual(oversized.exception.status_code, 413)

    def test_patient_code_is_normalized_and_validated(self) -> None:
        request = VerificationRequest(patient_code=" sc-2026-00124 ")
        self.assertEqual(request.patient_code, "SC-2026-00124")
        with self.assertRaises(ValidationError):
            VerificationRequest(patient_code="SC-2026-123")

    def test_declined_order_requires_reason_and_other_statuses_reject_reason(self) -> None:
        with self.assertRaises(ValidationError):
            LabOrderStatusUpdate(status="declined")
        with self.assertRaises(ValidationError):
            LabOrderStatusUpdate(status="completed", status_reason="not allowed")
        self.assertEqual(
            LabOrderStatusUpdate(status="declined", status_reason="Sample compromised").status_reason,
            "Sample compromised",
        )

    def test_lab_visit_grant_is_mandatory(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        db = GrantSession(None)

        with self.assertRaises(APIError) as missing_grant:
            _require_visit_grant(db, profile, uuid4())

        self.assertEqual(missing_grant.exception.status_code, 403)
        self.assertIn("staff_user_id", db.query)
        self.assertIn("expires_at > now()", db.query)

    def test_existing_progressed_lab_visits_can_be_opened_without_otp(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        patient_id = uuid4()
        visit_id = uuid4()

        for status in ("sample_collected", "in_progress", "completed"):
            with self.subTest(status=status):
                db = ProgressedVisitSession(status, patient_id, visit_id)

                access = _require_visit_access(db, profile, visit_id)  # type: ignore[arg-type]

                self.assertEqual(access["patient_id"], patient_id)
                self.assertIn("item.status in ('sample_collected', 'in_progress', 'completed')", db.queries[1])
                self.assertIn("visit.status not in ('paid', 'cancelled')", db.queries[1])

    def test_new_lab_orders_still_require_otp_to_change_status(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        visit_id = uuid4()
        order_id = uuid4()
        db = OrderedOrderSession(order_id, visit_id)

        with self.assertRaises(APIError) as missing_grant:
            update_lab_order_status(
                order_id,
                LabOrderStatusUpdate(status="sample_collected"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertEqual(missing_grant.exception.status_code, 403)

    def test_dashboard_qualifies_order_status_when_joining_visits(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        db = DashboardSession()

        dashboard = get_lab_dashboard(profile, db)

        self.assertEqual(dashboard.new_orders, 2)
        self.assertEqual(dashboard.reports_awaiting_upload, 4)
        self.assertEqual(dashboard.completed_today, 5)
        self.assertIn("item.status = 'ordered'", db.query)
        self.assertNotIn("where status =", db.query)
        self.assertIn("not exists", db.query)
        self.assertIn("report_item.order_item_id = item.id", db.query)
        self.assertIn("report.uploaded_at >= :day_start", db.query)
        self.assertIn("report.uploaded_at < :day_end", db.query)
        self.assertNotIn("verification_grants", db.query)

    def test_completed_report_history_is_available_without_an_active_verification_grant(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        report_id = uuid4()
        db = HistoricalReportsSession(
            rows=[
                {
                    "id": report_id,
                    "patient_name": "Test Patient",
                    "patient_code": "SC-2026-00123",
                    "visit_code": "VIS-2026-00001",
                    "uploaded_at": datetime(2026, 12, 28, 12, 30),
                    "test_names": ["Complete Blood Count"],
                }
            ]
        )

        reports = list_recent_lab_reports(profile, db)  # type: ignore[arg-type]

        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0].patient_name, "Test Patient")
        self.assertEqual(reports[0].test_names, ["Complete Blood Count"])
        self.assertEqual(reports[0].status, "uploaded")
        self.assertNotIn("verification_grants", db.query)

    def test_lab_staff_can_open_historical_report_without_an_active_verification_grant(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        report_id = uuid4()
        db = HistoricalReportsSession([], {"file_path": "private/test-report.pdf"})

        with patch("app.api.laboratory.create_signed_url", return_value="https://signed.example/report"):
            signed = get_lab_report_download_url(report_id, profile, db)  # type: ignore[arg-type]

        self.assertEqual(signed.url, "https://signed.example/report")
        self.assertNotIn("verification_grants", db.query)
        self.assertEqual(db.parameters, {"report_id": report_id})

    def test_lab_worklists_filter_current_order_statuses_and_pending_report_links(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        visit_id = uuid4()
        occurred_at = datetime(2026, 12, 28, 12, 30)

        for section, order_status, query_fragment in (
            ("ordered", "ordered", "item.status = 'ordered'"),
            ("sample_collected", "sample_collected", "item.status = 'sample_collected'"),
            ("in_progress", "in_progress", "item.status = 'in_progress'"),
            ("reports_to_upload", "completed", "not exists"),
        ):
            with self.subTest(section=section):
                db = WorklistSession(
                    [
                        {
                            "id": visit_id,
                            "visit_id": visit_id,
                            "patient_name": "Test Patient",
                            "patient_code": "SC-2026-00123",
                            "visit_code": "VIS-2026-00001",
                            "test_names": ["Complete Blood Count"],
                            "occurred_at": occurred_at,
                            "status": order_status,
                        }
                    ]
                )

                items = get_lab_worklist(section, profile, db)  # type: ignore[arg-type]

                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].patient_code, "SC-2026-00123")
                self.assertEqual(items[0].visit_code, "VIS-2026-00001")
                self.assertEqual(items[0].status, order_status)
                self.assertIn(query_fragment, db.query)

    def test_completed_today_worklist_uses_uploaded_report_records(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        report_id = uuid4()
        visit_id = uuid4()
        uploaded_at = datetime(2026, 12, 28, 12, 30)
        db = WorklistSession(
            [
                {
                    "id": report_id,
                    "visit_id": visit_id,
                    "report_id": report_id,
                    "patient_name": "Test Patient",
                    "patient_code": "SC-2026-00123",
                    "visit_code": "VIS-2026-00001",
                    "test_names": ["Complete Blood Count"],
                    "occurred_at": uploaded_at,
                    "status": "uploaded",
                }
            ]
        )

        items = get_lab_worklist("completed_today", profile, db)  # type: ignore[arg-type]

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, "uploaded")
        self.assertEqual(items[0].report_id, report_id)
        self.assertIn("report.uploaded_at >= :day_start", db.query)
        self.assertIn("report.uploaded_at < :day_end", db.query)
        self.assertEqual(set(db.parameters), {"day_start", "day_end"})  # type: ignore[arg-type]

    def test_declined_lab_order_does_not_create_a_charge(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="lab_staff",
            full_name="Lab Staff",
            email="lab@example.com",
            is_active=True,
        )
        visit_id = uuid4()
        order_id = uuid4()
        db = DeclinedLabOrderSession(visit_id, order_id)

        with (
            patch("app.api.laboratory._require_visit_access"),
            patch("app.api.laboratory.recompute_visit_status"),
            patch("app.api.laboratory._lab_visit_response", return_value=None),
        ):
            update_lab_order_status(
                order_id,
                LabOrderStatusUpdate(status="declined", status_reason="Patient declined"),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertTrue(any("update public.lab_order_items" in query for query in db.statements))
        self.assertFalse(any("insert into public.charges" in query for query in db.statements))

    def test_patient_report_download_is_scoped_to_the_signed_in_patient(self) -> None:
        patient_id = uuid4()
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Test Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=patient_id,
        )
        db = GrantSession(None)
        report_id = uuid4()

        with self.assertRaises(APIError) as missing_report:
            get_patient_report_download_url(report_id, profile, db)

        self.assertEqual(missing_report.exception.status_code, 404)
        self.assertIn("patient_id = :patient_id", db.query)
        self.assertEqual(db.parameters, {"report_id": report_id, "patient_id": patient_id})


if __name__ == "__main__":
    unittest.main()
