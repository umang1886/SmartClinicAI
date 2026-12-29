import unittest
import base64
from datetime import date
import json
from types import SimpleNamespace
from typing import cast
from uuid import uuid4
from unittest.mock import Mock, patch

from sqlalchemy.orm import Session

from app.api.auth import WRONG_STAFF_CREDENTIALS, staff_login
from app.core.errors import APIError
from app.core.security import (
    enforce_role,
    get_bearer_token,
    get_supabase_user,
    staff_role_matches,
)
from app.schemas.auth import (
    AuthProfile,
    RegistrationCompletionRequest,
    StaffLoginRequest,
    SupabaseAuthUser,
)


class FakeResult:
    def __init__(self, row: dict[str, object]) -> None:
        self.row = row

    def mappings(self) -> "FakeResult":
        return self

    def one_or_none(self) -> dict[str, object]:
        return self.row


class FakeDatabase:
    def __init__(self, row: dict[str, object]) -> None:
        self.row = row

    def execute(self, statement: object, parameters: object) -> FakeResult:
        self.statement = statement
        self.parameters = parameters
        return FakeResult(self.row)


class AuthSecurityTests(unittest.TestCase):
    def test_missing_bearer_token_has_a_distinct_error_code(self) -> None:
        with self.assertRaises(APIError) as error:
            get_bearer_token(None)

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail["code"], "MISSING_BEARER_TOKEN")

    def test_auth_user_phone_without_plus_is_normalized_to_e164(self) -> None:
        user = SupabaseAuthUser(
            id=uuid4(),
            phone="919876543210",
            phone_confirmed_at="2026-12-27T12:00:00Z",
        )

        self.assertEqual(user.phone, "+919876543210")

    def test_auth_user_without_a_phone_is_valid_for_email_staff_accounts(self) -> None:
        user = SupabaseAuthUser(id=uuid4(), phone="")

        self.assertIsNone(user.phone)

    def test_supabase_rejected_token_has_a_distinct_error_code(self) -> None:
        response = Mock(status_code=401)
        response.json.return_value = {"message": "Invalid JWT"}
        settings = SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_anon_key="test-public-key",
        )

        with (
            patch("app.core.security.get_settings", return_value=settings),
            patch("app.core.security.httpx.get", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            get_supabase_user("invalid-test-token")

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail["code"], "INVALID_SUPABASE_SESSION")

    def test_supabase_rejected_token_identifies_a_different_project(self) -> None:
        response = Mock(status_code=401)
        response.json.return_value = {"message": "Invalid JWT"}
        token_payload = base64.urlsafe_b64encode(
            json.dumps({"iss": "https://another-project.supabase.co/auth/v1"}).encode()
        ).decode().rstrip("=")
        token = f"header.{token_payload}.signature"
        settings = SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_anon_key="test-public-key",
        )

        with (
            patch("app.core.security.get_settings", return_value=settings),
            patch("app.core.security.httpx.get", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            get_supabase_user(token)

        self.assertEqual(error.exception.detail["code"], "TOKEN_PROJECT_MISMATCH")

    def test_supabase_rejected_token_identifies_expiration(self) -> None:
        response = Mock(status_code=401)
        response.json.return_value = {"message": "Invalid JWT"}
        token_payload = base64.urlsafe_b64encode(
            json.dumps({"iss": "https://example.supabase.co/auth/v1", "exp": 1}).encode()
        ).decode().rstrip("=")
        token = f"header.{token_payload}.signature"
        settings = SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_anon_key="test-public-key",
        )

        with (
            patch("app.core.security.get_settings", return_value=settings),
            patch("app.core.security.httpx.get", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            get_supabase_user(token)

        self.assertEqual(error.exception.detail["code"], "SUPABASE_TOKEN_EXPIRED")

    def test_supabase_rejected_api_key_has_a_distinct_error_code(self) -> None:
        response = Mock(status_code=401)
        response.json.return_value = {"message": "Invalid API key"}
        settings = SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_anon_key="test-public-key",
        )

        with (
            patch("app.core.security.get_settings", return_value=settings),
            patch("app.core.security.httpx.get", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            get_supabase_user("invalid-test-token")

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail["code"], "SUPABASE_API_KEY_REJECTED")

    def test_invalid_supabase_user_response_has_a_distinct_error_code(self) -> None:
        response = Mock(status_code=200)
        response.json.return_value = {}
        settings = SimpleNamespace(
            supabase_url="https://example.supabase.co",
            supabase_anon_key="test-public-key",
        )

        with (
            patch("app.core.security.get_settings", return_value=settings),
            patch("app.core.security.httpx.get", return_value=response),
            self.assertRaises(APIError) as error,
        ):
            get_supabase_user("valid-shaped-test-token")

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail["code"], "INVALID_SUPABASE_USER_RESPONSE")

    def test_public_registration_ignores_browser_supplied_role(self) -> None:
        registration = RegistrationCompletionRequest.model_validate(
            {
                "full_name": "Test Patient",
                "email": "patient@example.com",
                "dob": date(1990, 1, 1),
                "gender": "prefer_not_to_say",
                "role": "doctor",
            }
        )

        self.assertFalse(hasattr(registration, "role"))

    def test_staff_login_requires_matching_active_non_patient_role(self) -> None:
        doctor = AuthProfile(
            id=uuid4(),
            role="doctor",
            full_name="Test Doctor",
            email="doctor@example.com",
            is_active=True,
        )
        inactive_doctor = doctor.model_copy(update={"is_active": False})
        patient = doctor.model_copy(update={"role": "patient"})

        self.assertTrue(staff_role_matches(doctor, "doctor"))
        self.assertFalse(staff_role_matches(doctor, "pharmacist"))
        self.assertFalse(staff_role_matches(inactive_doctor, "doctor"))
        self.assertFalse(staff_role_matches(patient, "patient"))
        self.assertFalse(staff_role_matches(None, "doctor"))

    def test_staff_login_uses_same_error_for_role_mismatch_and_inactive_accounts(self) -> None:
        auth_user_id = str(uuid4())
        session = {
            "user": {"id": auth_user_id},
            "access_token": "test-access-token",
            "refresh_token": "test-refresh-token",
        }
        cases = (
            {"id": auth_user_id, "role": "doctor", "full_name": "Test Doctor", "email": "doctor@example.com", "is_active": True},
            {"id": auth_user_id, "role": "pharmacist", "full_name": "Test Pharmacist", "email": "pharmacist@example.com", "is_active": False},
        )

        with patch("app.api.auth._staff_password_sign_in", return_value=session):
            for profile_row in cases:
                with self.subTest(role=profile_row["role"], active=profile_row["is_active"]):
                    request = StaffLoginRequest(
                        role="pharmacist",
                        email="staff@example.com",
                        password="test-password",
                    )
                    with self.assertRaises(APIError) as error:
                        staff_login(request, cast(Session, FakeDatabase(profile_row)))

                    self.assertEqual(error.exception.status_code, 401)
                    self.assertEqual(error.exception.detail["message"], WRONG_STAFF_CREDENTIALS)

    def test_patient_profile_is_denied_from_staff_role_guard(self) -> None:
        patient = AuthProfile(
            id=uuid4(),
            role="patient",
            full_name="Test Patient",
            email=None,
            is_active=True,
        )

        with self.assertRaises(APIError) as error:
            enforce_role(patient, {"doctor"})

        self.assertEqual(error.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
