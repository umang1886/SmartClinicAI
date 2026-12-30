import unittest
from datetime import datetime
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from app.api import reception, reception_workflow
from app.core.errors import APIError
from app.core.ids import next_visit_code, next_visit_token
from app.schemas.auth import AuthProfile
from app.schemas.appointments import ReceptionPatientCreate
from app.schemas.reception import DoctorScheduleUpdate, VisitCheckInRequest, VisitCheckInResponse
from app.services.appointments import INDIA_TIME


class ScalarResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one(self) -> object:
        return self.value

    def scalar_one_or_none(self) -> object:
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
            raise AssertionError("Expected one result row.")
        return self.row


class CheckInSession:
    def __init__(
        self,
        appointment: dict[str, object] | None,
        existing_visit: dict[str, object] | None,
        *,
        appointment_update_succeeds: bool = True,
    ) -> None:
        self.appointment = appointment
        self.existing_visit = existing_visit
        self.appointment_update_succeeds = appointment_update_succeeds
        self.statements: list[str] = []
        self.committed = False
        self.rolled_back = False

    def execute(self, statement: object, parameters: object) -> object:
        _ = parameters
        query = str(statement)
        self.statements.append(query)
        if "from public.appointments" in query and "for update" in query:
            return MappingResult(self.appointment)
        if "from public.patients" in query:
            return ScalarResult(True)
        if "from public.doctors as doctor" in query:
            return ScalarResult(True)
        if "from public.visits" in query and "select visit_code" in query:
            return MappingResult(self.existing_visit)
        if "insert into public.visits" in query:
            return ScalarResult(uuid4())
        if "update public.appointments" in query:
            return ScalarResult(uuid4() if self.appointment_update_succeeds else None)
        return ScalarResult(None)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class WalkInPatientSession:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.parameters: list[dict[str, object]] = []
        self.patient_id = uuid4()
        self.committed = False

    def execute(self, statement: object, parameters: dict[str, object]) -> object:
        query = str(statement)
        self.statements.append(query)
        self.parameters.append(parameters)
        if "insert into public.patients" in query:
            return MappingResult(
                {
                    "id": self.patient_id,
                    "patient_code": "SC-2026-00124",
                    "full_name": "Test Patient",
                    "phone": "+919876543210",
                    "email": None,
                    "dob": None,
                }
            )
        return ScalarResult(None)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        pass


class WalkInConsentTests(unittest.TestCase):
    def test_walk_in_patient_whatsapp_consent_is_persisted(self) -> None:
        profile = AuthProfile(
            id=uuid4(),
            role="receptionist",
            full_name="Receptionist",
            email="reception@example.com",
            is_active=True,
        )
        db = WalkInPatientSession()

        with patch("app.api.reception.next_patient_code", return_value="SC-2026-00124"):
            reception.create_walk_in_patient(
                ReceptionPatientCreate(
                    full_name="Test Patient",
                    phone="+919876543210",
                    consent_whatsapp=True,
                ),
                profile,
                db,  # type: ignore[arg-type]
            )

        self.assertIn("consent_whatsapp", db.statements[0])
        self.assertTrue(db.parameters[0]["consent_whatsapp"])
        self.assertTrue(db.committed)


class CounterSession:
    def __init__(self, values: list[int]) -> None:
        self.values = iter(values)
        self.parameters: list[dict[str, object]] = []

    def execute(self, statement: object, parameters: dict[str, object]) -> ScalarResult:
        _ = statement
        self.parameters.append(parameters)
        return ScalarResult(next(self.values))


class ReportingResult:
    def __init__(self, *, row: dict[str, object] | None = None, rows: list[dict[str, object]] | None = None) -> None:
        self.row = row
        self.rows = rows or []

    def mappings(self) -> "ReportingResult":
        return self

    def one(self) -> dict[str, object]:
        if self.row is None:
            raise AssertionError("Expected one reporting row.")
        return self.row

    def all(self) -> list[dict[str, object]]:
        return self.rows


class ReportingSession:
    def __init__(self, result: ReportingResult) -> None:
        self.result = result

    def execute(self, statement: object, parameters: object) -> ReportingResult:
        _ = statement, parameters
        return self.result


class ScheduleCapacitySession:
    def __init__(self, booked_times: list[datetime]) -> None:
        self.booked_times = booked_times
        self.statements: list[str] = []
        self.rolled_back = False

    def execute(self, statement: object, parameters: object) -> object:
        _ = parameters
        query = str(statement)
        self.statements.append(query)
        if "from public.doctors where id = :doctor_id for update" in query:
            return ScalarResult(uuid4())
        if "from public.appointments" in query:
            return ReportingResult(rows=[{"starts_at": starts_at} for starts_at in self.booked_times])
        raise AssertionError(f"Unexpected query: {query}")

    def rollback(self) -> None:
        self.rolled_back = True


class ReceptionWorkflowTests(unittest.TestCase):
    def test_visit_code_and_daily_token_use_expected_formats_and_counter_keys(self) -> None:
        visit_date = datetime(2030, 4, 3, tzinfo=INDIA_TIME).date()
        session = CounterSession([7, 12])

        visit_code = next_visit_code(session, visit_date.year)  # type: ignore[arg-type]
        token = next_visit_token(session, visit_date)  # type: ignore[arg-type]

        self.assertEqual(visit_code, "VIS-2030-00007")
        self.assertEqual(token, 12)
        self.assertEqual(session.parameters[0], {"year": 2030})
        self.assertEqual(
            session.parameters[1],
            {"key": "visit-token-2030-04-03", "year": 2030, "visit_date": visit_date},
        )

    def test_dashboard_returns_daily_workflow_counts(self) -> None:
        report_date = datetime(2030, 4, 3, tzinfo=INDIA_TIME).date()
        session = ReportingSession(
            ReportingResult(row={"appointments": 5, "checked_in": 3, "waiting": 2, "pending_bills": 1})
        )

        result = reception_workflow.get_reception_dashboard(  # type: ignore[arg-type]
            db=session,
            dashboard_date=report_date,
        )

        self.assertEqual(result.date, report_date)
        self.assertEqual((result.appointments, result.checked_in, result.waiting, result.pending_bills), (5, 3, 2, 1))

    def test_live_queue_returns_visit_and_token_details(self) -> None:
        visit_id = uuid4()
        patient_id = uuid4()
        doctor_id = uuid4()
        visit_date = datetime(2030, 4, 3, tzinfo=INDIA_TIME).date()
        session = ReportingSession(
            ReportingResult(
                rows=[
                    {
                        "id": visit_id,
                        "visit_code": "VIS-2030-00007",
                        "token_no": 12,
                        "visit_date": visit_date,
                        "patient_id": patient_id,
                        "patient_code": "SC-2030-00001",
                        "patient_name": "Test Patient",
                        "doctor_id": doctor_id,
                        "doctor_name": "Test Doctor",
                        "appointment_id": None,
                        "appointment_time": None,
                        "status": "waiting",
                        "created_at": datetime(2030, 4, 3, 9, tzinfo=INDIA_TIME),
                    }
                ]
            )
        )

        result = reception_workflow.get_live_queue(  # type: ignore[arg-type]
            db=session,
            queue_date=visit_date,
        )

        self.assertEqual(len(result), 1)
        self.assertEqual((result[0].visit_code, result[0].token_no, result[0].status), ("VIS-2030-00007", 12, "waiting"))

    def test_check_in_creates_visit_and_updates_appointment_in_one_transaction(self) -> None:
        patient_id = uuid4()
        doctor_id = uuid4()
        appointment_id = uuid4()
        visit_id = uuid4()
        appointment = {
            "patient_id": patient_id,
            "doctor_id": doctor_id,
            "starts_at": datetime.now(INDIA_TIME),
            "status": "confirmed",
        }
        session = CheckInSession(appointment, None)
        expected = VisitCheckInResponse(
            id=visit_id,
            visit_code=f"VIS-{datetime.now(INDIA_TIME).year}-00001",
            patient_id=patient_id,
            patient_code="SC-2026-00001",
            patient_name="Test Patient",
            doctor_id=doctor_id,
            doctor_name="Test Doctor",
            appointment_id=appointment_id,
            token_no=1,
            visit_date=datetime.now(INDIA_TIME).date(),
            status="waiting",
        )

        with (
            patch.object(reception_workflow, "next_visit_code", return_value=expected.visit_code),
            patch.object(reception_workflow, "next_visit_token", return_value=1),
            patch.object(reception_workflow, "_visit_response", return_value=expected),
        ):
            result = reception_workflow.check_in_patient(
                VisitCheckInRequest(appointment_id=appointment_id),
                profile=AuthProfile(
                    id=uuid4(), role="receptionist", full_name="Reception", email=None, is_active=True,
                ),
                db=session,  # type: ignore[arg-type]
            )

        self.assertEqual(result.visit_code, expected.visit_code)
        self.assertTrue(session.committed)
        self.assertTrue(any("insert into public.visits" in query for query in session.statements))
        self.assertTrue(any("update public.appointments" in query for query in session.statements))

    def test_check_in_rejects_patient_with_an_open_visit(self) -> None:
        session = CheckInSession(None, {"visit_code": "VIS-2026-00002"})
        with self.assertRaises(APIError) as raised:
            reception_workflow.check_in_patient(
                VisitCheckInRequest(patient_id=uuid4(), doctor_id=uuid4()),
                profile=AuthProfile(
                    id=uuid4(), role="receptionist", full_name="Reception", email=None, is_active=True,
                ),
                db=session,  # type: ignore[arg-type]
            )

        self.assertEqual(raised.exception.detail["code"], "OPEN_VISIT_EXISTS")
        self.assertFalse(any("insert into public.visits" in query for query in session.statements))
        self.assertFalse(session.committed)

    def test_check_in_rolls_back_visit_when_appointment_status_update_fails(self) -> None:
        appointment_id = uuid4()
        session = CheckInSession(
            {
                "patient_id": uuid4(),
                "doctor_id": uuid4(),
                "starts_at": datetime.now(INDIA_TIME),
                "status": "confirmed",
            },
            None,
            appointment_update_succeeds=False,
        )

        with patch.object(reception_workflow, "next_visit_code", return_value="VIS-2030-00001"), patch.object(
            reception_workflow, "next_visit_token", return_value=1,
        ):
            with self.assertRaises(APIError) as raised:
                reception_workflow.check_in_patient(
                    VisitCheckInRequest(appointment_id=appointment_id),
                    profile=AuthProfile(
                        id=uuid4(), role="receptionist", full_name="Reception", email=None, is_active=True,
                    ),
                    db=session,  # type: ignore[arg-type]
                )

        self.assertEqual(raised.exception.detail["code"], "APPOINTMENT_NOT_CHECK_IN_READY")
        self.assertTrue(session.rolled_back)
        self.assertFalse(session.committed)

    def test_check_in_requires_appointment_or_complete_walk_in_details(self) -> None:
        with self.assertRaises(ValidationError):
            VisitCheckInRequest(patient_id=uuid4())

    def test_schedule_rejects_end_time_before_start_time(self) -> None:
        with self.assertRaises(ValidationError):
            DoctorScheduleUpdate(
                doctor_id=uuid4(),
                weekday=1,
                start_time="17:00",
                end_time="09:00",
                slot_minutes=30,
            )

    def test_schedule_capacity_must_be_positive(self) -> None:
        schedule = DoctorScheduleUpdate(
            doctor_id=uuid4(),
            weekday=1,
            start_time="09:00",
            end_time="17:00",
            slot_minutes=30,
            max_patients_per_slot=4,
        )
        self.assertEqual(schedule.max_patients_per_slot, 4)
        with self.assertRaises(ValidationError):
            DoctorScheduleUpdate(
                doctor_id=uuid4(),
                weekday=1,
                start_time="09:00",
                end_time="17:00",
                slot_minutes=30,
                max_patients_per_slot=0,
            )

    def test_schedule_cannot_lower_capacity_below_existing_future_bookings(self) -> None:
        starts_at = datetime(2030, 4, 3, 9, 0, tzinfo=INDIA_TIME)
        session = ScheduleCapacitySession([starts_at, starts_at])
        payload = DoctorScheduleUpdate(
            doctor_id=uuid4(),
            weekday=starts_at.weekday(),
            start_time="09:00",
            end_time="17:00",
            slot_minutes=30,
            max_patients_per_slot=1,
        )

        with self.assertRaises(APIError) as error:
            reception_workflow._validate_schedule_capacity(session, payload)  # type: ignore[arg-type]

        self.assertEqual(error.exception.detail["code"], "SCHEDULE_CAPACITY_BELOW_BOOKINGS")
        self.assertTrue(session.rolled_back)
        self.assertIn("for update", session.statements[0])
