import os
import unittest
from unittest.mock import patch

from app.core.config import Settings, get_settings
from scripts.seed import STAFF_SEEDS, SupabaseAdmin, build_config, normalize_database_url


def valid_environment() -> dict[str, str]:
    environment = {
        "APP_ENV": "development",
        "DATABASE_URL": "postgresql://seed:db-secret@localhost:54322/postgres",
        "SUPABASE_URL": "http://localhost:54321",
        "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
    }
    for index, spec in enumerate(STAFF_SEEDS, start=1):
        environment[spec.email_env] = f"staff{index}@example.com"
        environment[spec.password_env] = f"test-password-{index}"
    return environment


class SeedConfigTests(unittest.TestCase):
    def test_settings_repr_hides_supabase_service_role_key(self) -> None:
        settings = Settings(
            app_env="development",
            frontend_url="http://localhost:5173",
            database_url=None,
            supabase_url="http://localhost:54321",
            supabase_anon_key="public-key",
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

    def test_requires_credentials_for_every_staff_role(self) -> None:
        environment = valid_environment()
        del environment["SEED_DOCTOR_TWO_PASSWORD"]

        with self.assertRaisesRegex(ValueError, "SEED_DOCTOR_TWO_PASSWORD"):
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

    def test_supabase_url_must_be_absolute_http(self) -> None:
        environment = valid_environment()
        environment["SUPABASE_URL"] = "localhost:54321"

        with self.assertRaisesRegex(ValueError, "absolute HTTP"):
            build_config(environment)

    def test_remote_seed_requires_explicit_opt_in(self) -> None:
        environment = valid_environment()
        environment["DATABASE_URL"] = "postgresql://seed:secret@db.example.com/postgres"
        environment["SUPABASE_URL"] = "https://clinic.supabase.co"

        with self.assertRaisesRegex(ValueError, "remote database"):
            build_config(environment)

        environment["SEED_ALLOW_REMOTE_DATABASE"] = "true"
        self.assertEqual(build_config(environment).app_env, "development")

    def test_config_repr_never_contains_database_or_staff_secrets(self) -> None:
        environment = valid_environment()
        config = build_config(environment)
        rendered = repr(config)

        self.assertNotIn("secret", rendered)
        self.assertNotIn("test-service-role-key", rendered)
        self.assertNotIn("test-password", rendered)

    def test_staff_auth_seed_is_idempotent_and_does_not_assign_a_role(self) -> None:
        admin = SupabaseAdmin("http://localhost:54321", "test-key")
        created_payloads: list[dict[str, object]] = []

        def fake_request(method: str, path: str, payload: dict[str, object] | None = None) -> object:
            if method == "GET":
                return {"users": []}
            if method == "POST":
                assert payload is not None
                created_payloads.append(payload)
                return {"id": "test-auth-user-id"}
            raise AssertionError(f"Unexpected Auth admin request: {method} {path}")

        with patch.object(admin, "request", side_effect=fake_request):
            first_id = admin.ensure_user("doctor@example.com", "temporary-test-password", "Test Doctor")
            second_id = admin.ensure_user("doctor@example.com", "temporary-test-password", "Test Doctor")

        self.assertEqual(first_id, second_id)
        self.assertEqual(len(created_payloads), 1)
        self.assertNotIn("role", created_payloads[0]["user_metadata"])


if __name__ == "__main__":
    unittest.main()
