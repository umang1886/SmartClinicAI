import unittest
from contextlib import nullcontext
from datetime import date
from typing import cast
from uuid import uuid4

from sqlalchemy.orm import Session

from app.api.auth import complete_registration
from app.core.errors import APIError
from app.schemas.auth import RegistrationCompletionRequest, SupabaseAuthUser


class RegistrationResult:
    def __init__(self, row: dict[str, object] | None = None, scalar: object = None) -> None:
        self.row = row
        self.scalar = scalar

    def mappings(self) -> "RegistrationResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def scalar_one_or_none(self) -> object:
        return self.scalar


class WalkInRegistrationDatabase:
    def __init__(self, patient_id: object, patient_code: str) -> None:
        self.patient_id = patient_id
        self.patient_code = patient_code
        self.statements: list[str] = []
        self.patient_update_parameters: dict[str, object] | None = None

    def begin(self):
        return nullcontext()

    def execute(self, statement: object, parameters: dict[str, object]) -> RegistrationResult:
        query = str(statement)
        self.statements.append(query)
        if "select role, is_active from public.profiles" in query:
            return RegistrationResult()
        if "select id, patient_code, phone" in query:
            return RegistrationResult()
        if "select id, patient_code, user_id" in query:
            return RegistrationResult(
                {"id": self.patient_id, "patient_code": self.patient_code, "user_id": None},
            )
        if "insert into public.profiles" in query:
            return RegistrationResult(scalar=parameters["id"])
        if "update public.patients" in query:
            self.patient_update_parameters = parameters
            return RegistrationResult(
                {"id": self.patient_id, "patient_code": self.patient_code},
            )
        raise AssertionError(f"Unexpected registration query: {query}")


class PatientRegistrationLinkTests(unittest.TestCase):
    def test_unconfirmed_phone_cannot_complete_registration_and_is_logged(self) -> None:
        payload = RegistrationCompletionRequest(
            full_name="Test Patient",
            email="patient@example.com",
            dob=date(1990, 1, 1),
            gender="prefer_not_to_say",
        )
        user = SupabaseAuthUser(
            id=uuid4(),
            phone="+919876543210",
            phone_confirmed_at=None,
        )

        with (
            self.assertLogs("app.api.auth", level="WARNING") as logs,
            self.assertRaises(APIError) as error,
        ):
            complete_registration(payload, user, cast(Session, object()))

        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(error.exception.detail["code"], "PHONE_UNVERIFIED")
        self.assertIn("Supabase phone is not confirmed", logs.output[0])
        self.assertNotIn(user.phone, logs.output[0])

    def test_existing_walk_in_patient_keeps_same_patient_code_after_signup(self) -> None:
        auth_user_id = uuid4()
        walk_in_id = uuid4()
        walk_in_code = "SC-2026-00135"
        database = WalkInRegistrationDatabase(walk_in_id, walk_in_code)
        payload = RegistrationCompletionRequest(
            full_name="Test Patient",
            email="patient@example.com",
            dob=date(1990, 1, 1),
            gender="prefer_not_to_say",
        )
        user = SupabaseAuthUser(
            id=auth_user_id,
            phone="+919876543210",
            phone_confirmed_at="2026-12-27T12:00:00Z",
        )

        result = complete_registration(payload, user, cast(Session, database))

        self.assertEqual(result.patient_code, walk_in_code)
        self.assertEqual(result.profile.patient_id, walk_in_id)
        self.assertEqual(database.patient_update_parameters["user_id"], auth_user_id)
        self.assertEqual(database.patient_update_parameters["patient_id"], walk_in_id)
        self.assertFalse(any("insert into public.counters" in query for query in database.statements))


if __name__ == "__main__":
    unittest.main()
