import unittest
from datetime import date, datetime, time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError

from app.api.patient import create_patient_appointment, list_next_available_doctor_slots
from app.api.reception import create_reception_appointment
from app.core.errors import APIError
from app.core.security import AuthProfile
from app.schemas.appointments import (
    AppointmentCreate,
    PatientAppointment,
    ReceptionAppointment,
    ReceptionAppointmentCreate,
)
from app.services.appointments import (
    INDIA_TIME,
    appointment_conflict,
    available_slots,
    slot_availability,
    validate_slot,
)


class ScalarResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value

    def scalar_one(self) -> object:
        if self.value is None:
            raise AssertionError("Expected a scalar result.")
        return self.value


class MappingResult:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def mappings(self) -> "MappingResult":
        return self

    def all(self) -> list[dict[str, object]]:
        return self.rows


class SlotDatabase:
    def __init__(
        self,
        schedules: list[dict[str, object]],
        booked: list[dict[str, object]] | None = None,
        *,
        on_leave: bool = False,
    ) -> None:
        self.schedules = schedules
        self.booked = booked or []
        self.on_leave = on_leave
        self.statements: list[str] = []
        self.last_parameters: dict[str, object] = {}

    def execute(self, statement: object, parameters: object) -> object:
        self.statements.append(str(statement))
        self.last_parameters = parameters if isinstance(parameters, dict) else {}
        query = str(statement)
        if "doctor_leaves" in query:
            return ScalarResult(self.on_leave)
        if "select 1 from public.doctors as d" in query:
            return ScalarResult(True)
        if "select id from public.doctors" in query:
            return ScalarResult(True)
        if "doctor_schedules" in query:
            return MappingResult(self.schedules)
        if "select starts_at, count(*)" in query:
            counts: dict[datetime, int] = {}
            for row in self.booked:
                starts_at = row["starts_at"]
                if isinstance(starts_at, datetime) and row.get("status", "confirmed") != "cancelled":
                    counts[starts_at] = counts.get(starts_at, 0) + 1
            return MappingResult(
                [{"starts_at": starts_at, "booked_count": count} for starts_at, count in counts.items()]
            )
        if "select count(*) from public.appointments" in query:
            starts_at = self.last_parameters["starts_at"]
            return ScalarResult(
                sum(
                    1 for row in self.booked
                    if row["starts_at"] == starts_at
                    and row.get("status", "confirmed") != "cancelled"
                    and (
                        self.last_parameters.get("exclude_appointment_id") is None
                        or row.get("id") != self.last_parameters["exclude_appointment_id"]
                    )
                )
            )
        raise AssertionError(f"Unexpected query: {query}")


class FailingCommitSession:
    def __init__(self, error: IntegrityError) -> None:
        self.error = error
        self.rolled_back = False

    def commit(self) -> None:
        raise self.error

    def rollback(self) -> None:
        self.rolled_back = True


class PatientBookingConflictSession(FailingCommitSession):
    def __init__(self, error: IntegrityError, patient_id: object, appointment_id: object) -> None:
        super().__init__(error)
        self.patient_id = patient_id
        self.appointment_id = appointment_id

    def execute(self, statement: object, parameters: object) -> ScalarResult:
        _ = parameters
        query = str(statement)
        if "select id from public.patients" in query:
            return ScalarResult(self.patient_id)
        if "select 1 from public.doctors" in query:
            return ScalarResult(True)
        if "insert into public.appointments" in query:
            return ScalarResult(self.appointment_id)
        raise AssertionError(f"Unexpected query: {query}")


class AppointmentTests(unittest.TestCase):
    def test_available_slots_excludes_booked_and_past_times(self) -> None:
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)
        database = SlotDatabase(
            [{"start_time": time(9), "end_time": time(10), "slot_minutes": 30}],
            [{"starts_at": datetime(2027, 1, 4, 9, 30, tzinfo=INDIA_TIME)}],
        )

        slots = available_slots(
            database,  # type: ignore[arg-type]
            doctor_id,
            appointment_date,
            now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
        )

        self.assertEqual([slot["label"] for slot in slots], ["09:00 AM"])

    def test_slot_availability_reports_capacity_and_hides_full_slots_from_voice_choices(self) -> None:
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)
        booked = [
            {"starts_at": datetime(2027, 1, 4, 9, 0, tzinfo=INDIA_TIME)},
            {"starts_at": datetime(2027, 1, 4, 9, 0, tzinfo=INDIA_TIME)},
        ]
        database = SlotDatabase(
            [{
                "start_time": time(9),
                "end_time": time(10),
                "slot_minutes": 30,
                "max_patients_per_slot": 2,
            }],
            booked,
        )

        slots = slot_availability(
            database,  # type: ignore[arg-type]
            doctor_id,
            appointment_date,
            now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
        )

        self.assertEqual(
            [(slot["booked_count"], slot["capacity"], slot["is_available"]) for slot in slots],
            [(2, 2, False), (0, 2, True)],
        )
        self.assertEqual([slot["label"] for slot in available_slots(
            database,  # type: ignore[arg-type]
            doctor_id,
            appointment_date,
            now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
        )], ["09:30 AM"])

    def test_cancelled_appointment_immediately_releases_capacity(self) -> None:
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)
        database = SlotDatabase(
            [{
                "start_time": time(9),
                "end_time": time(9, 30),
                "slot_minutes": 30,
                "max_patients_per_slot": 1,
            }],
            [{
                "starts_at": datetime(2027, 1, 4, 9, 0, tzinfo=INDIA_TIME),
                "status": "cancelled",
            }],
        )

        slots = available_slots(
            database,  # type: ignore[arg-type]
            doctor_id,
            appointment_date,
            now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
        )

        self.assertEqual([slot["label"] for slot in slots], ["09:00 AM"])

    def test_next_slot_suggestions_search_upcoming_dates(self) -> None:
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)
        next_slot = {
            "starts_at": datetime(2027, 1, 6, 9, 0, tzinfo=INDIA_TIME),
            "label": "09:00 AM",
            "booked_count": 1,
            "capacity": 2,
            "is_available": True,
        }

        with patch("app.api.patient.available_slots", side_effect=[[], [next_slot]]):
            suggestions = list_next_available_doctor_slots(
                doctor_id,
                appointment_date,
                SlotDatabase([]),  # type: ignore[arg-type]
                limit=1,
            )

        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0].slot_date, date(2027, 1, 6))
        self.assertEqual(suggestions[0].label, "09:00 AM")

    def test_validate_slot_locks_doctor_and_enforces_configured_capacity(self) -> None:
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)
        schedule = {
            "weekday": appointment_date.weekday(),
            "start_time": time(9),
            "end_time": time(10),
            "slot_minutes": 30,
            "max_patients_per_slot": 2,
        }
        starts_at = datetime(2027, 1, 4, 9, 0, tzinfo=INDIA_TIME)
        database = SlotDatabase(
            [schedule],
            [{"starts_at": starts_at}],
        )

        validate_slot(
            database,  # type: ignore[arg-type]
            doctor_id,
            starts_at,
            now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
        )
        self.assertIn("from public.doctors where id = :doctor_id for update", database.statements[0])

        database.booked.extend([
            {"starts_at": starts_at},
            {"starts_at": starts_at},
        ])
        with self.assertRaises(APIError) as full:
            validate_slot(
                database,  # type: ignore[arg-type]
                doctor_id,
                starts_at,
                now=datetime(2027, 1, 4, 8, 0, tzinfo=INDIA_TIME),
            )

        self.assertEqual(full.exception.detail["code"], "SLOT_FULL")
        self.assertEqual(full.exception.detail["message"], "This slot is full. Choose another available time.")

    def test_available_slots_returns_empty_on_leave_or_past_date(self) -> None:
        database = SlotDatabase(
            [{"start_time": time(9), "end_time": time(10), "slot_minutes": 30}],
            on_leave=True,
        )
        doctor_id = uuid4()
        appointment_date = date(2027, 1, 4)

        self.assertEqual(
            available_slots(
                database,  # type: ignore[arg-type]
                doctor_id,
                appointment_date,
                now=datetime(2027, 1, 3, 10, 0, tzinfo=INDIA_TIME),
            ),
            [],
        )
        self.assertEqual(
            available_slots(
                database,  # type: ignore[arg-type]
                doctor_id,
                date(2027, 1, 3),
                now=datetime(2027, 1, 4, 10, 0, tzinfo=INDIA_TIME),
            ),
            [],
        )

    def test_unique_active_slot_violation_becomes_slot_taken(self) -> None:
        original_error = RuntimeError("duplicate key")
        original_error.diag = SimpleNamespace(constraint_name="appointments_doctor_slot_capacity")  # type: ignore[attr-defined]
        database = FailingCommitSession(IntegrityError("insert", {}, original_error))
        appointment = ReceptionAppointment(
            id=uuid4(),
            patient_id=uuid4(),
            patient_code="SC-2027-00001",
            patient_name="Test Patient",
            patient_phone="+919999999999",
            doctor_id=uuid4(),
            doctor_name="Test Doctor",
            speciality="General Medicine",
            starts_at=datetime(2027, 1, 4, 9, 0, tzinfo=ZoneInfo("UTC")),
            reason="Consultation",
            status="confirmed",
            cancellation_reason=None,
        )
        payload = ReceptionAppointmentCreate(
            patient_id=appointment.patient_id,
            doctor_id=appointment.doctor_id,
            starts_at=appointment.starts_at,
        )
        profile = AuthProfile(
            id=uuid4(),
            role="receptionist",
            full_name="Test Receptionist",
            email="reception@example.com",
            is_active=True,
        )

        with patch("app.api.reception._create_reception_appointment", return_value=appointment):
            with self.assertRaises(APIError) as error:
                create_reception_appointment(payload, profile, database)  # type: ignore[arg-type]

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail["code"], "SLOT_FULL")
        self.assertTrue(database.rolled_back)

    def test_patient_booking_reports_concurrent_slot_conflict(self) -> None:
        original_error = RuntimeError("duplicate key")
        original_error.diag = SimpleNamespace(constraint_name="appointments_doctor_slot_active_uq")  # type: ignore[attr-defined]
        patient_id = uuid4()
        appointment_id = uuid4()
        database = PatientBookingConflictSession(
            IntegrityError("insert", {}, original_error),
            patient_id,
            appointment_id,
        )
        profile = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Test Patient",
            email="patient@example.com",
            is_active=True,
            patient_id=patient_id,
            patient_code="SC-2027-00001",
        )
        payload = AppointmentCreate(
            doctor_id=uuid4(),
            starts_at=datetime(2027, 1, 4, 9, 0, tzinfo=ZoneInfo("UTC")),
        )
        appointment = PatientAppointment(
            id=appointment_id,
            doctor_id=payload.doctor_id,
            doctor_name="Test Doctor",
            speciality="General Medicine",
            starts_at=payload.starts_at,
            reason="",
            status="confirmed",
        )

        with (
            patch("app.api.patient.validate_slot", return_value=payload.starts_at),
            patch("app.api.patient._appointment_response", return_value=appointment),
            patch("app.api.patient.schedule_appointment_notifications"),
            self.assertRaises(APIError) as error,
        ):
            create_patient_appointment(payload, profile, database)  # type: ignore[arg-type]

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail["code"], "SLOT_FULL")
        self.assertTrue(database.rolled_back)

    def test_only_the_named_slot_constraint_is_classified_as_slot_conflict(self) -> None:
        matching = RuntimeError("duplicate")
        matching.diag = SimpleNamespace(constraint_name="appointments_doctor_slot_capacity")  # type: ignore[attr-defined]
        other = RuntimeError("duplicate")
        other.diag = SimpleNamespace(constraint_name="patients_phone_key")  # type: ignore[attr-defined]

        self.assertTrue(appointment_conflict(IntegrityError("insert", {}, matching)))
        self.assertFalse(appointment_conflict(IntegrityError("insert", {}, other)))


if __name__ == "__main__":
    unittest.main()
