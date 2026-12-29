import unittest
from datetime import date, datetime
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from app.api import doctor
from app.api.doctor import (
    _doctor_id,
    _owned_visit,
    _queue_appointment_status,
    _queue_visit_status,
    complete_doctor_visit,
    get_doctor_queue,
)
from app.core.errors import APIError
from app.schemas.auth import AuthProfile
from app.schemas.doctor import DoctorVisitWorkspace, LabOrdersCreate, PrescriptionUpdate, VisitComplete
from app.services.visits import recompute_visit_status


class ScalarResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value

    def scalar_one(self) -> object:
        return self.value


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


class DoctorQueueSession:
    def __init__(
        self,
        doctor_id: object,
        appointments: list[dict[str, object]],
        visits: list[dict[str, object]],
        completed_visits: list[dict[str, object]],
    ) -> None:
        self.doctor_id = doctor_id
        self.appointments = appointments
        self.visits = visits
        self.completed_visits = completed_visits

    def execute(self, statement: object, _parameters: object) -> object:
        query = str(statement)
        if "select id from public.doctors" in query:
            return ScalarResult(self.doctor_id)
        if "from public.appointments as appointment" in query:
            return RowsResult(self.appointments)
        if "visit.status in ('lab_pending'" in query:
            return RowsResult(self.completed_visits)
        if "from public.visits as visit" in query:
            return RowsResult(self.visits)
        raise AssertionError(f"Unexpected query: {query}")


class RecomputeSession:
    def __init__(
        self,
        *,
        completed_at: datetime | None,
        pending_lab: bool = False,
        pending_prescription: bool = False,
    ) -> None:
        self.completed_at = completed_at
        self.pending_lab = pending_lab
        self.pending_prescription = pending_prescription
        self.updated_status: str | None = None

    def execute(self, statement: object, parameters: object) -> object:
        _ = parameters
        query = str(statement)
        if "select visit.status, consultation.completed_at" in query:
            return MappingResult({"status": "with_doctor", "completed_at": self.completed_at})
        if "from public.lab_order_items" in query:
            return ScalarResult(self.pending_lab)
        if "from public.prescriptions" in query:
            return ScalarResult(self.pending_prescription)
        if "update public.visits set status" in query:
            self.updated_status = parameters["status"]  # type: ignore[index]
            return ScalarResult(None)
        raise AssertionError(f"Unexpected query: {query}")


class AccessSession:
    def __init__(self, result: object) -> None:
        self.result = result
        self.query = ""

    def execute(self, statement: object, _parameters: object) -> object:
        _ = _parameters
        self.query = str(statement)
        return self.result


class CompleteSession:
    def __init__(self, visit_id: object, doctor_id: object, appointment_id: object) -> None:
        self.visit_id = visit_id
        self.doctor_id = doctor_id
        self.appointment_id = appointment_id
        self.statements: list[str] = []
        self.committed = False

    def execute(self, statement: object, parameters: object) -> object:
        _ = parameters
        query = str(statement)
        self.statements.append(query)
        if "select id from public.doctors" in query:
            return ScalarResult(self.doctor_id)
        if "from public.visits as visit" in query:
            return MappingResult(
                {
                    "id": self.visit_id,
                    "patient_id": uuid4(),
                    "doctor_id": self.doctor_id,
                    "appointment_id": self.appointment_id,
                    "visit_code": "VIS-2030-00001",
                    "token_no": 1,
                    "visit_date": date(2030, 4, 3),
                    "status": "with_doctor",
                    "follow_up_date": None,
                    "patient_code": "SC-2030-00001",
                    "patient_name": "Test Patient",
                    "allergies": "",
                    "conditions": "",
                }
            )
        if "select 1 from public.invoices" in query:
            return ScalarResult(None)
        if "select id, symptoms, observations" in query:
            return MappingResult(
                {
                    "id": uuid4(),
                    "symptoms": "Cough",
                    "observations": "",
                    "assessment": "Stable",
                    "diagnosis": "Upper respiratory infection",
                    "notes": "",
                }
            )
        if "select doctor.consultation_fee_paise" in query:
            return MappingResult({"consultation_fee_paise": 25000, "full_name": "Test Doctor"})
        if "update public.appointments" in query:
            return ScalarResult(uuid4())
        return ScalarResult(None)

    def commit(self) -> None:
        self.committed = True


class DoctorWorkflowTests(unittest.TestCase):
    def test_doctor_queue_keeps_appointment_and_visit_statuses_separate(self) -> None:
        doctor_id = uuid4()
        starts_at = datetime(2026, 12, 28, 10, 30)
        appointments = [
            {
                "id": uuid4(),
                "patient_code": f"SC-2026-{index:05d}",
                "patient_name": "Test Patient",
                "starts_at": starts_at,
                "reason": "Consultation",
                "status": status,
                "was_rescheduled": was_rescheduled,
            }
            for index, (status, was_rescheduled) in enumerate(
                (
                    ("confirmed", False),
                    ("confirmed", True),
                    ("cancelled", True),
                    ("checked_in", False),
                    ("completed", False),
                ),
                start=1,
            )
        ]

        def visit_row(index: int, status: str) -> dict[str, object]:
            return {
                "id": uuid4(),
                "visit_code": f"VIS-2026-{index:05d}",
                "token_no": index,
                "patient_code": f"SC-2026-{index:05d}",
                "patient_name": "Test Patient",
                "allergies": "",
                "conditions": "",
                "appointment_time": starts_at,
                "status": status,
            }

        visits = [visit_row(1, "waiting"), visit_row(2, "with_doctor"), visit_row(3, "lab_pending")]
        completed_visits = [visit_row(4, "paid")]
        session = DoctorQueueSession(doctor_id, appointments, visits, completed_visits)
        profile = AuthProfile(
            id=uuid4(), role="doctor", full_name="Test Doctor", email=None, is_active=True,
        )

        queue = get_doctor_queue(profile, session)  # type: ignore[arg-type]

        self.assertEqual(
            [appointment.appointment_status for appointment in queue.appointments],
            ["confirmed", "rescheduled", "cancelled", None, None],
        )
        self.assertEqual(queue.appointments[0].visit_status, "awaiting_check_in")
        self.assertIsNone(queue.appointments[2].visit_status)
        self.assertEqual(
            [visit.visit_status for visit in queue.visits],
            ["waiting", "in_progress", "completed"],
        )
        self.assertEqual(queue.visits[0].patient_code, "SC-2026-00001")
        self.assertEqual(queue.visits[0].visit_code, "VIS-2026-00001")
        self.assertEqual(queue.completed_visits[0].visit_status, "completed")

    def test_queue_appointment_status_distinguishes_rescheduled_and_cancelled(self) -> None:
        self.assertEqual(_queue_appointment_status("confirmed", False), "confirmed")
        self.assertEqual(_queue_appointment_status("confirmed", True), "rescheduled")
        self.assertEqual(_queue_appointment_status("cancelled", True), "cancelled")

    def test_queue_visit_status_maps_operational_states_to_consultation_states(self) -> None:
        for operational_status, expected in (
            ("waiting", "waiting"),
            ("with_doctor", "in_progress"),
            ("lab_pending", "completed"),
            ("pharmacy_pending", "completed"),
            ("ready_for_billing", "completed"),
            ("paid", "completed"),
        ):
            with self.subTest(operational_status=operational_status):
                self.assertEqual(_queue_visit_status(operational_status), expected)

    def test_queue_status_mapping_rejects_unexpected_states(self) -> None:
        self.assertIsNone(_queue_appointment_status("checked_in", False))
        self.assertIsNone(_queue_appointment_status("completed", False))
        with self.assertRaises(ValueError):
            _queue_appointment_status("no_show", False)
        with self.assertRaises(ValueError):
            _queue_visit_status("cancelled")

    def test_status_recompute_waits_until_consultation_is_completed(self) -> None:
        session = RecomputeSession(completed_at=None, pending_lab=True, pending_prescription=True)

        result = recompute_visit_status(session, uuid4())  # type: ignore[arg-type]

        self.assertEqual(result, "with_doctor")
        self.assertIsNone(session.updated_status)

    def test_status_recompute_prioritizes_pending_lab_work(self) -> None:
        session = RecomputeSession(completed_at=datetime.now(), pending_lab=True, pending_prescription=True)

        result = recompute_visit_status(session, uuid4())  # type: ignore[arg-type]

        self.assertEqual(result, "lab_pending")
        self.assertEqual(session.updated_status, "lab_pending")

    def test_status_recompute_moves_to_pharmacy_when_only_prescription_is_pending(self) -> None:
        session = RecomputeSession(completed_at=datetime.now(), pending_prescription=True)

        result = recompute_visit_status(session, uuid4())  # type: ignore[arg-type]

        self.assertEqual(result, "pharmacy_pending")

    def test_status_recompute_moves_to_billing_when_no_work_remains(self) -> None:
        session = RecomputeSession(completed_at=datetime.now())

        result = recompute_visit_status(session, uuid4())  # type: ignore[arg-type]

        self.assertEqual(result, "ready_for_billing")

    def test_doctor_cannot_open_another_doctors_visit(self) -> None:
        session = AccessSession(MappingResult(None))

        with self.assertRaises(APIError) as raised:
            _owned_visit(session, uuid4(), uuid4())  # type: ignore[arg-type]

        self.assertEqual(raised.exception.detail["code"], "VISIT_NOT_FOUND")
        self.assertIn("visit.doctor_id = :doctor_id", session.query)

    def test_doctor_role_without_doctor_profile_is_rejected(self) -> None:
        profile = AuthProfile(
            id=uuid4(), role="doctor", full_name="Doctor", email=None, is_active=True,
        )

        with self.assertRaises(APIError) as raised:
            _doctor_id(AccessSession(ScalarResult(None)), profile)  # type: ignore[arg-type]

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail["code"], "DOCTOR_PROFILE_NOT_FOUND")

    def test_completing_a_visit_creates_consultation_charge_and_recomputes_status(self) -> None:
        visit_id = uuid4()
        doctor_id = uuid4()
        appointment_id = uuid4()
        session = CompleteSession(visit_id, doctor_id, appointment_id)
        profile = AuthProfile(
            id=uuid4(), role="doctor", full_name="Test Doctor", email=None, is_active=True,
        )
        workspace = DoctorVisitWorkspace(
            id=visit_id,
            visit_code="VIS-2030-00001",
            status="ready_for_billing",
            follow_up_date=date(2030, 4, 10),
            is_locked=False,
            consultation=None,
            prescription_items=[],
            lab_orders=[],
        )

        with (
            patch.object(doctor, "recompute_visit_status", return_value="ready_for_billing") as recompute,
            patch.object(doctor, "_visit_workspace", return_value=workspace),
        ):
            result = complete_doctor_visit(
                visit_id,
                VisitComplete(follow_up_date=date(2030, 4, 10)),
                profile,
                session,  # type: ignore[arg-type]
            )

        self.assertEqual(result.status, "ready_for_billing")
        self.assertTrue(session.committed)
        self.assertTrue(any("insert into public.charges" in query for query in session.statements))
        self.assertTrue(any("update public.appointments" in query for query in session.statements))
        recompute.assert_called_once_with(session, visit_id)

    def test_prescription_and_lab_orders_reject_duplicate_catalog_items(self) -> None:
        medicine_id = uuid4()
        test_id = uuid4()

        with self.assertRaises(ValidationError):
            PrescriptionUpdate(
                items=[
                    {
                        "medicine_id": medicine_id,
                        "dosage": "1 tablet",
                        "frequency": "daily",
                        "duration": "5 days",
                        "quantity": 5,
                    },
                    {
                        "medicine_id": medicine_id,
                        "dosage": "1 tablet",
                        "frequency": "daily",
                        "duration": "5 days",
                        "quantity": 5,
                    },
                ]
            )
        with self.assertRaises(ValidationError):
            LabOrdersCreate(test_ids=[test_id, test_id])
