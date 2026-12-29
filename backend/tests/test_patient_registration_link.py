import unittest
from datetime import datetime, timezone
from typing import cast
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy.orm import Session

from app.api.auth import verify_patient_registration, _verify_code
from app.core.errors import APIError
from app.schemas.auth import (
    AuthMeResponse,
    AuthSessionResponse,
    PatientRegistrationVerifyRequest,
)


class RegistrationResult:
    def __init__(
        self,
        *,
        row: dict[str, object] | None = None,
        scalar: object = None,
    ) -> None:
        self.row = row
        self.scalar = scalar

    def mappings(self) -> "RegistrationResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row

    def one(self) -> dict[str, object]:
        if self.row is None:
            raise AssertionError("Expected one result row.")
        return self.row

    def scalar_one(self) -> object:
        return self.scalar

    def scalar_one_or_none(self) -> object:
        return self.scalar


class VerificationDatabase:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.approved_at: datetime | None = None
        self.approved_code_hash: str | None = None

    def execute(self, statement: object, _parameters: object = None) -> RegistrationResult:
        query = str(statement)
        self.statements.append(query)
        if "select verification_sid, attempts" in query:
            return RegistrationResult(
                row={
                    "verification_sid": "VE-test",
                    "attempts": 0,
                    "approved_at": self.approved_at,
                    "approved_code_hash": self.approved_code_hash,
                    "verified_at": None,
                    "last_sent_at": datetime.now(timezone.utc),
                }
            )
        if "set verified_at = now()" in query:
            return RegistrationResult(scalar="+919876543210")
        return RegistrationResult()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class PatientRegistrationDatabase(VerificationDatabase):
    def __init__(self) -> None:
        super().__init__()
        self.patient_id = uuid4()
        self.profile_id: object | None = None

    def execute(self, statement: object, parameters: object = None) -> RegistrationResult:
        query = str(statement)
        self.statements.append(query)
        if "set verified_at = now()" in query:
            return RegistrationResult(scalar="+919876543210")
        if "select id, patient_code, user_id from public.patients" in query:
            return RegistrationResult()
        if "select exists (" in query and "lower(email)" in query:
            return RegistrationResult(scalar=False)
        if "insert into public.profiles" in query:
            self.profile_id = parameters["id"]
            return RegistrationResult(scalar=self.profile_id)
        if "insert into public.patients" in query:
            return RegistrationResult(
                row={"id": self.patient_id, "patient_code": "SC-2026-00135"}
            )
        return RegistrationResult()


class PatientRegistrationLinkTests(unittest.TestCase):
    def test_invalid_twilio_code_does_not_create_patient_profile(self) -> None:
        database = VerificationDatabase()
        with (
            patch("app.api.auth.check_phone_verification", return_value=False) as check,
            patch("app.api.auth.hash_otp_approval", return_value="approved-hash"),
            self.assertRaises(APIError) as error,
        ):
            _verify_code(
                cast(Session, database),
                "+919876543210",
                "patient_registration",
                "123456",
            )

        check.assert_called_once_with("+919876543210", "123456", "VE-test")
        self.assertEqual(error.exception.detail["code"], "INVALID_OTP")
        self.assertFalse(any("insert into public.profiles" in query for query in database.statements))
        self.assertTrue(any("attempts = attempts + 1" in query for query in database.statements))

    def test_approved_twilio_code_is_saved_for_atomic_completion(self) -> None:
        database = VerificationDatabase()
        with (
            patch("app.api.auth.check_phone_verification", return_value=True) as check,
            patch("app.api.auth.hash_otp_approval", return_value="approved-hash"),
        ):
            _verify_code(
                cast(Session, database),
                "+919876543210",
                "patient_registration",
                "123456",
            )

        check.assert_called_once_with("+919876543210", "123456", "VE-test")
        self.assertTrue(any("set approved_at = now()" in query for query in database.statements))
        self.assertEqual(database.commits, 1)

    def test_approved_code_can_retry_database_work_but_not_twilio_verification(self) -> None:
        database = VerificationDatabase()
        database.approved_at = datetime.now(timezone.utc)
        database.approved_code_hash = "approved-hash"
        with (
            patch("app.api.auth.hash_otp_approval", return_value="approved-hash"),
            patch("app.api.auth.check_phone_verification") as check,
        ):
            _verify_code(
                cast(Session, database),
                "+919876543210",
                "patient_registration",
                "123456",
            )

        check.assert_not_called()
        self.assertEqual(database.commits, 0)

    def test_registration_requires_twilio_approval_before_creating_profile(self) -> None:
        database = PatientRegistrationDatabase()
        profile_id = uuid4()
        session = AuthSessionResponse(
            access_token="signed-access-token",
            refresh_token="opaque-refresh-token-with-sufficient-length",
            expires_in=900,
            token_type="bearer",
            profile=AuthMeResponse(
                id=profile_id,
                role="patient",
                full_name="Test Patient",
                email="patient@example.com",
                patient_id=database.patient_id,
                patient_code="SC-2026-00135",
            ),
        )
        payload = PatientRegistrationVerifyRequest(
            phone="+919876543210",
            code="123456",
            password="a-strong-password",
            full_name="Test Patient",
            email="patient@example.com",
            dob="1990-01-01",
            gender="prefer_not_to_say",
        )

        with (
            patch("app.api.auth._verify_code") as verify,
            patch("app.api.auth.hash_otp_approval", return_value="approved-hash"),
            patch("app.api.auth.next_patient_code", return_value="SC-2026-00135"),
            patch("app.api.auth._issue_session", return_value=session),
        ):
            result = verify_patient_registration(payload, cast(Session, database))

        verify.assert_called_once_with(database, payload.phone, "patient_registration", payload.code)
        self.assertEqual(result, session)
        self.assertTrue(any("insert into public.profiles" in query for query in database.statements))
        self.assertTrue(any("insert into public.auth_credentials" in query for query in database.statements))
        self.assertTrue(any("set verified_at = now()" in query for query in database.statements))
        self.assertEqual(database.commits, 1)

    def test_registration_database_failure_rolls_back_otp_consumption(self) -> None:
        database = PatientRegistrationDatabase()
        payload = PatientRegistrationVerifyRequest(
            phone="+919876543210",
            code="123456",
            password="a-strong-password",
            full_name="Test Patient",
            email="patient@example.com",
            dob="1990-01-01",
            gender="prefer_not_to_say",
        )

        with (
            patch("app.api.auth._verify_code"),
            patch("app.api.auth.hash_otp_approval", return_value="approved-hash"),
            patch("app.api.auth.next_patient_code", return_value="SC-2026-00135"),
            patch("app.api.auth._issue_session", side_effect=RuntimeError("database unavailable")),
            self.assertRaisesRegex(RuntimeError, "database unavailable"),
        ):
            verify_patient_registration(payload, cast(Session, database))

        self.assertTrue(any("set verified_at = now()" in query for query in database.statements))
        self.assertEqual(database.commits, 0)
        self.assertEqual(database.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
