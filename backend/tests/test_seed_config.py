import os
import unittest
from typing import cast
from unittest.mock import patch

from app.core.config import Settings, get_settings
from sqlalchemy.engine import Connection
from scripts.seed import STAFF_SEEDS, build_config, normalize_database_url, seed_staff_profiles


class SeedProfileResult:
    def __init__(self, *, rows: list[dict[str, object]] | None = None, value: object = None) -> None:
        self.rows = rows or []
        self.value = value

    def mappings(self) -> "SeedProfileResult":
        return self

    def all(self) -> list[dict[str, object]]:
        return self.rows

    def scalar_one(self) -> object:
        return self.value


class SeedProfileConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def execute(self, statement: object, parameters: dict[str, object]) -> SeedProfileResult:
        query = str(statement)
        self.calls.append((query, parameters))
        if query.strip().startswith("select id, role"):
            return SeedProfileResult(rows=[{"id": "doctor-profile", "role": "doctor"}])
        return SeedProfileResult(value="doctor-profile")


def valid_environment() -> dict[str, str]:
    environment = {
        "APP_ENV": "development",
        "DATABASE_URL": "postgresql://seed:db-secret@localhost:54322/postgres",
    }
    for index, spec in enumerate(STAFF_SEEDS, start=1):
        environment[spec.email_env] = f"staff{index}@example.com"
        environment[spec.phone_env] = f"+9198765432{index:02d}"
    return environment


class SeedConfigTests(unittest.TestCase):
    def test_seed_refreshes_staff_phone_when_existing_profile_matches_email(self) -> None:
        connection = SeedProfileConnection()
        doctor = STAFF_SEEDS[1]

        result = seed_staff_profiles(
            cast(Connection, connection),
            ((doctor, "doctor@example.com", "+919876543202"),),
        )

        update_query, update_params = connection.calls[1]
        self.assertIn("phone = :phone", update_query)
        self.assertEqual(update_params["phone"], "+919876543202")
        self.assertEqual(result, {"doctor": ["doctor-profile"]})

    def test_settings_repr_hides_supabase_service_role_key(self) -> None:
        settings = Settings(
            app_env="development",
            frontend_url="http://localhost:5173",
            database_url=None,
            supabase_url="http://localhost:54321",
            supabase_service_role_key="private-service-role-key",
            sms_provider="mock",
        )

        self.assertNotIn("private-service-role-key", repr(settings))

    def test_settings_allow_multiple_exact_frontend_origins(self) -> None:
        with patch.dict(
            os.environ,
            {
                "FRONTEND_URL": "https://smartclinic.vercel.app/",
                "FRONTEND_URLS": " https://preview.example.com,https://clinic.example.com/,https://smartclinic.vercel.app ",
            },
        ):
            settings = get_settings()

        self.assertEqual(
            settings.frontend_origins,
            (
                "https://smartclinic.vercel.app",
                "https://preview.example.com",
                "https://clinic.example.com",
            ),
        )

    def test_requires_phone_number_for_every_staff_role(self) -> None:
        environment = valid_environment()
        del environment["SEED_DOCTOR_TWO_PHONE"]

        with self.assertRaisesRegex(ValueError, "SEED_DOCTOR_TWO_PHONE"):
            build_config(environment)

    def test_rejects_production_before_connecting(self) -> None:
        environment = valid_environment()
        environment["APP_ENV"] = "production"

        with self.assertRaisesRegex(ValueError, "cannot be seeded"):
            build_config(environment)

    def test_requires_explicit_development_environment(self) -> None:
        environment = valid_environment()
        del environment["APP_ENV"]

        with self.assertRaisesRegex(ValueError, "unset environments"):
            build_config(environment)

    def test_requires_distinct_staff_emails(self) -> None:
        environment = valid_environment()
        environment["SEED_PHARMACIST_EMAIL"] = environment["SEED_RECEPTIONIST_EMAIL"]

        with self.assertRaisesRegex(ValueError, "distinct email"):
            build_config(environment)

    def test_normalizes_postgres_urls_for_psycopg_three(self) -> None:
        self.assertEqual(
            normalize_database_url("postgres://user:pass@localhost/db"),
            "postgresql+psycopg://user:pass@localhost/db",
        )
        self.assertEqual(
            normalize_database_url("postgresql://user:pass@localhost/db"),
            "postgresql+psycopg://user:pass@localhost/db",
        )

    def test_remote_seed_requires_explicit_opt_in(self) -> None:
        environment = valid_environment()
        environment["DATABASE_URL"] = "postgresql://seed:secret@db.example.com/postgres"

        with self.assertRaisesRegex(ValueError, "remote database"):
            build_config(environment)

        environment["SEED_ALLOW_REMOTE_DATABASE"] = "true"
        self.assertEqual(build_config(environment).app_env, "development")

    def test_config_repr_never_contains_database_or_staff_secrets(self) -> None:
        environment = valid_environment()
        config = build_config(environment)
        rendered = repr(config)

        self.assertNotIn("secret", rendered)
        self.assertNotIn("db-secret", rendered)

    def test_staff_seed_requires_distinct_e164_phone_numbers(self) -> None:
        environment = valid_environment()
        environment["SEED_PHARMACIST_PHONE"] = environment["SEED_RECEPTIONIST_PHONE"]

        with self.assertRaisesRegex(ValueError, "distinct phone"):
            build_config(environment)


if __name__ == "__main__":
    unittest.main()
