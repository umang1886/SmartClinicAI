import unittest
from types import SimpleNamespace
from typing import cast
from uuid import uuid4
from unittest.mock import patch

import jwt
from sqlalchemy.orm import Session

from app.core.errors import APIError
from app.core.security import enforce_role, get_bearer_token, get_current_profile, staff_role_matches
from app.schemas.auth import AuthProfile
from app.services.auth_tokens import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)


class FakeResult:
    def __init__(self, row: dict[str, object] | None = None) -> None:
        self.row = row

    def mappings(self) -> "FakeResult":
        return self

    def one_or_none(self) -> dict[str, object] | None:
        return self.row


class FakeDatabase:
    def __init__(self, row: dict[str, object] | None) -> None:
        self.row = row

    def execute(self, statement: object, parameters: object) -> FakeResult:
        self.statement = str(statement)
        self.parameters = parameters
        return FakeResult(self.row)


class AuthSecurityTests(unittest.TestCase):
    def test_missing_bearer_token_has_a_distinct_error_code(self) -> None:
        with self.assertRaises(APIError) as error:
            get_bearer_token(None)

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail["code"], "MISSING_BEARER_TOKEN")

    def test_backend_jwt_round_trips_profile_id_and_rejects_wrong_signature(self) -> None:
        profile_id = uuid4()
        settings = SimpleNamespace(jwt_signing_secret="a-test-signing-secret-that-is-long-enough")

        with patch("app.services.auth_tokens.get_settings", return_value=settings):
            token = create_access_token(profile_id)
            self.assertEqual(decode_access_token(token), profile_id)

            other_secret_token = jwt.encode(
                {"sub": str(profile_id), "iss": "smartclinic-api", "token_use": "access"},
                "a-different-test-secret-that-is-long",
                algorithm="HS256",
            )
            with self.assertRaises(APIError) as error:
                decode_access_token(other_secret_token)

        self.assertEqual(error.exception.detail["code"], "INVALID_ACCESS_TOKEN")

    def test_jwt_requires_a_strong_configured_signing_secret(self) -> None:
        with (
            patch("app.services.auth_tokens.get_settings", return_value=SimpleNamespace(jwt_signing_secret="short")),
            self.assertRaises(APIError) as error,
        ):
            create_access_token(uuid4())

        self.assertEqual(error.exception.detail["code"], "AUTH_UNAVAILABLE")

    def test_patient_password_hash_is_salted_and_verified(self) -> None:
        first = hash_password("a-long-test-password")
        second = hash_password("a-long-test-password")

        self.assertNotEqual(first, second)
        self.assertTrue(verify_password("a-long-test-password", first))
        self.assertFalse(verify_password("wrong-password", first))

    def test_refresh_token_hash_is_deterministic(self) -> None:
        self.assertEqual(hash_refresh_token("opaque-token"), hash_refresh_token("opaque-token"))
        self.assertNotEqual(hash_refresh_token("opaque-token"), hash_refresh_token("other-token"))

    def test_access_token_resolves_a_current_database_profile(self) -> None:
        profile_id = uuid4()
        token = "valid-shaped-test-token"
        row = {
            "id": profile_id,
            "role": "patient",
            "full_name": "Test Patient",
            "email": "patient@example.com",
            "is_active": True,
            "patient_id": uuid4(),
            "patient_code": "SC-2026-00100",
        }
        db = FakeDatabase(row)
        with patch("app.core.security.decode_access_token", return_value=profile_id):
            profile = get_current_profile(token, cast(Session, db))

        self.assertEqual(profile.id, profile_id)
        self.assertIn("left join public.patients", db.statement)

    def test_unknown_profile_and_inactive_profile_are_rejected(self) -> None:
        with patch("app.core.security.decode_access_token", return_value=uuid4()):
            with self.assertRaises(APIError) as missing:
                get_current_profile("token", cast(Session, FakeDatabase(None)))
        self.assertEqual(missing.exception.detail["code"], "ACCOUNT_NOT_FOUND")

        row = {
            "id": uuid4(),
            "role": "doctor",
            "full_name": "Inactive Doctor",
            "email": None,
            "is_active": False,
            "patient_id": None,
            "patient_code": None,
        }
        with (
            patch("app.core.security.decode_access_token", return_value=row["id"]),
            self.assertRaises(APIError) as inactive,
        ):
            get_current_profile("token", cast(Session, FakeDatabase(row)))
        self.assertEqual(inactive.exception.detail["code"], "ACCOUNT_INACTIVE")

    def test_staff_role_guard_matches_only_active_non_patient_profile(self) -> None:
        doctor = AuthProfile(
            id=uuid4(),
            role="doctor",
            full_name="Test Doctor",
            email="doctor@example.com",
            is_active=True,
        )
        self.assertTrue(staff_role_matches(doctor, "doctor"))
        self.assertFalse(staff_role_matches(doctor, "pharmacist"))
        self.assertFalse(staff_role_matches(doctor.model_copy(update={"is_active": False}), "doctor"))
        self.assertFalse(staff_role_matches(doctor.model_copy(update={"role": "patient"}), "patient"))
        self.assertFalse(staff_role_matches(None, "doctor"))

        with self.assertRaises(APIError) as error:
            enforce_role(doctor, {"pharmacist"})
        self.assertEqual(error.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
