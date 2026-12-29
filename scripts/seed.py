from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
load_dotenv(BACKEND_DIR / ".env", override=False)


@dataclass(frozen=True)
class StaffSeed:
    role: str
    email_env: str
    phone_env: str
    full_name: str


STAFF_SEEDS = (
    StaffSeed("receptionist", "SEED_RECEPTIONIST_EMAIL", "SEED_RECEPTIONIST_PHONE", "Seed Receptionist"),
    StaffSeed("doctor", "SEED_DOCTOR_ONE_EMAIL", "SEED_DOCTOR_ONE_PHONE", "Dr. Arjun"),
    StaffSeed("doctor", "SEED_DOCTOR_TWO_EMAIL", "SEED_DOCTOR_TWO_PHONE", "Dr. Nitesh"),
    StaffSeed("lab_staff", "SEED_LAB_STAFF_EMAIL", "SEED_LAB_STAFF_PHONE", "Seed Lab Staff"),
    StaffSeed("pharmacist", "SEED_PHARMACIST_EMAIL", "SEED_PHARMACIST_PHONE", "Seed Pharmacist"),
)


@dataclass(frozen=True)
class SeedConfig:
    app_env: str
    database_url: str = field(repr=False)
    staff: tuple[tuple[StaffSeed, str, str], ...] = field(repr=False)


def build_config(env: dict[str, str]) -> SeedConfig:
    app_env = env.get("APP_ENV", "").strip().lower()
    if app_env not in {"development", "test"}:
        raise ValueError("Set APP_ENV=development or APP_ENV=test; production and unset environments cannot be seeded.")

    database_url = env.get("DATABASE_URL", "").strip()
    if not database_url:
        raise ValueError("Missing required configuration: DATABASE_URL.")
    database_host = make_url(normalize_database_url(database_url)).host
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if database_host not in local_hosts and env.get("SEED_ALLOW_REMOTE_DATABASE", "").strip().lower() != "true":
        raise ValueError(
            "Refusing to seed a remote database by default; set SEED_ALLOW_REMOTE_DATABASE=true "
            "only for a non-production development project."
        )

    staff: list[tuple[StaffSeed, str, str]] = []
    seen_emails: set[str] = set()
    seen_phones: set[str] = set()
    missing_staff: list[str] = []
    for spec in STAFF_SEEDS:
        email = env.get(spec.email_env, "").strip().lower()
        phone = env.get(spec.phone_env, "").strip()
        if not phone:
            missing_staff.append(spec.phone_env)
        if phone and not re.fullmatch(r"\+[1-9]\d{7,14}", phone):
            raise ValueError(f"{spec.phone_env} must be a phone number in E.164 format.")
        if email and email in seen_emails:
            raise ValueError("Each seeded staff account must use a distinct email address.")
        if phone and phone in seen_phones:
            raise ValueError("Each seeded staff account must use a distinct phone number.")
        if email:
            seen_emails.add(email)
        if phone:
            seen_phones.add(phone)
        staff.append((spec, email, phone))
    if missing_staff:
        raise ValueError(f"Missing staff phone configuration: {', '.join(missing_staff)}.")

    return SeedConfig(
        app_env=app_env,
        database_url=normalize_database_url(database_url),
        staff=tuple(staff),
    )


def normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return database_url


def insert_if_missing(
    connection: Connection,
    table: str,
    identity: dict[str, Any],
    values: dict[str, Any],
) -> tuple[Any, bool]:
    if not identity:
        raise ValueError("A seed record needs a unique identity.")
    fields = {**identity, **values}
    columns = ", ".join(fields)
    binds = ", ".join(f":{column}" for column in fields)
    conflict_columns = ", ".join(identity)
    inserted = connection.execute(
        text(
            f"insert into public.{table} ({columns}) values ({binds}) "
            f"on conflict ({conflict_columns}) do nothing returning id"
        ),
        fields,
    ).scalar_one_or_none()
    if inserted is not None:
        return inserted, True

    where_clause = " and ".join(f"{column} = :{column}" for column in identity)
    existing = connection.execute(
        text(f"select id from public.{table} where {where_clause}"),
        identity,
    ).scalar_one_or_none()
    if existing is None:
        raise RuntimeError(f"Could not find an existing seed record in {table} after a conflict.")
    return existing, False


def seed_staff_profiles(
    connection: Connection,
    staff: tuple[tuple[StaffSeed, str, str], ...],
) -> dict[str, list[Any]]:
    profile_ids: dict[str, list[Any]] = {}
    for spec, email, phone in staff:
        existing = connection.execute(
            text(
                """
                select id, role
                from public.profiles
                where phone = :phone
                   or (:email is not null and lower(email) = lower(:email))
                limit 2
                """
            ),
            {"phone": phone, "email": email or None},
        ).mappings().all()
        if len(existing) > 1:
            raise RuntimeError("Multiple staff profiles already use a seeded phone number.")
        if existing:
            if existing[0]["role"] != spec.role:
                raise RuntimeError("A seeded phone number is already assigned to a different staff role.")
            result = connection.execute(
                text(
                    """
                    update public.profiles
                    set full_name = :full_name, email = :email, phone = :phone
                    where id = :id
                    returning id
                    """
                ),
                {
                    "id": existing[0]["id"],
                    "full_name": spec.full_name,
                    "email": email or None,
                    "phone": phone,
                },
            ).scalar_one()
        else:
            result = connection.execute(
                text(
                    """
                    insert into public.profiles (id, role, full_name, email, phone)
                    values (:id, :role, :full_name, :email, :phone)
                    returning id
                    """
                ),
                {
                    "id": uuid4(),
                    "role": spec.role,
                    "full_name": spec.full_name,
                    "email": email or None,
                    "phone": phone,
                },
            ).scalar_one()
        profile_ids.setdefault(spec.role, []).append(result)
    return profile_ids


def seed_catalog(connection: Connection, doctor_profile_ids: list[Any]) -> dict[str, int]:
    if len(doctor_profile_ids) != 2:
        raise RuntimeError("The seed requires exactly two doctor staff profiles.")
    doctors = (
        (doctor_profile_ids[0], "General Medicine", 50_000),
        (doctor_profile_ids[1], "Internal Medicine", 60_000),
    )
    doctor_ids: list[Any] = []
    for user_id, speciality, fee in doctors:
        doctor_id, _ = insert_if_missing(
            connection,
            "doctors",
            {"user_id": user_id},
            {"speciality": speciality, "consultation_fee_paise": fee},
        )
        doctor_ids.append(doctor_id)

    schedule_count = 0
    for doctor_id in doctor_ids:
        for weekday in range(6):
            insert_if_missing(
                connection,
                "doctor_schedules",
                {
                    "doctor_id": doctor_id,
                    "weekday": weekday,
                    "start_time": time(9, 0),
                    "end_time": time(17, 0),
                },
                {"slot_minutes": 30},
            )
            schedule_count += 1

    patient_count = 0
    today = date.today()
    for number in range(1, 11):
        insert_if_missing(
            connection,
            "patients",
            {"patient_code": f"SC-{today.year}-{125 + number - 1:05d}"},
            {
                "full_name": f"Test Patient {number:02d}",
                "phone": f"+910000000{number:03d}",
                "email": f"patient{number:03d}@example.com",
                "dob": date(1985 + (number % 20), (number % 12) + 1, (number % 27) + 1),
                "gender": ("female", "male")[number % 2],
                "allergies": "No known allergies" if number % 3 else "Test record: penicillin",
                "conditions": "Test data only",
                "consent_ai": False,
                "consent_calls": False,
                "consent_whatsapp": False,
            },
        )
        patient_count += 1

    tests = (
        ("Complete Blood Count", "CBC", 30_000),
        ("Fasting Glucose", "GLUCOSE", 10_000),
        ("Lipid Profile", "LIPID", 80_000),
        ("Thyroid Profile", "THYROID", 60_000),
        ("Urine Routine", "URINE", 20_000),
        ("Liver Function Test", "LFT", 90_000),
    )
    for name, code, price in tests:
        insert_if_missing(
            connection,
            "lab_tests",
            {"code": code},
            {"name": name, "price_paise": price, "is_active": True},
        )

    suppliers = (
        ("Seed Pharma Supplies", "seed-pharma-supplies@example.com"),
        ("Seed WellCare Distributors", "seed-wellcare@example.com"),
    )
    supplier_ids: list[Any] = []
    for name, email in suppliers:
        supplier_id, _ = insert_if_missing(
            connection,
            "suppliers",
            {"name": name},
            {"email": email, "address": "Synthetic seed data"},
        )
        supplier_ids.append(supplier_id)

    medicines = (
        ("Paracetamol 500 mg", "Seed Generic Labs", "tablet", 20, "PARA", 3_000, 1_000),
        ("Amoxicillin 500 mg", "Seed Generic Labs", "capsule", 15, "AMOX", 6_000, 2_500),
        ("Cetirizine 10 mg", "Seed Wellness", "tablet", 15, "CETI", 2_000, 500),
        ("Metformin 500 mg", "Seed Wellness", "tablet", 25, "METF", 4_000, 1_500),
    )
    today_utc = datetime.now(timezone.utc)
    purchase_ids: dict[Any, Any] = {}
    batch_count = 0
    for medicine_index, (medicine_name, manufacturer, unit, min_stock, code, sell_price, buy_price) in enumerate(medicines):
        medicine_id, _ = insert_if_missing(
            connection,
            "medicines",
            {"name": medicine_name},
            {
                "manufacturer": manufacturer,
                "unit": unit,
                "min_stock": min_stock,
                "is_active": True,
            },
        )
        supplier_id = supplier_ids[medicine_index % len(supplier_ids)]
        purchase_id = purchase_ids.get(supplier_id)
        if purchase_id is None:
            supplier_label = "PHARMA" if supplier_id == supplier_ids[0] else "WELLCARE"
            purchase_id, _ = insert_if_missing(
                connection,
                "purchases",
                {"invoice_reference": f"SEED-{supplier_label}-OPENING"},
                {
                    "supplier_id": supplier_id,
                    "received_at": today_utc,
                    "status": "received",
                },
            )
            purchase_ids[supplier_id] = purchase_id

        for batch_suffix, days_until_expiry, initial_quantity in (
            ("VALID", 365, 120),
            ("NEAR", 30, 20),
            ("EXPIRED", -1, 5),
        ):
            batch_id, _ = insert_if_missing(
                connection,
                "medicine_batches",
                {"medicine_id": medicine_id, "batch_no": f"SEED-{code}-{batch_suffix}"},
                {
                    "supplier_id": supplier_id,
                    "expiry_date": today + timedelta(days=days_until_expiry),
                    "purchase_price_paise": buy_price,
                    "selling_price_paise": sell_price,
                    "qty_available": initial_quantity,
                    "received_at": today_utc,
                },
            )
            insert_if_missing(
                connection,
                "purchase_items",
                {"purchase_id": purchase_id, "batch_id": batch_id},
                {"quantity": initial_quantity, "purchase_price_paise": buy_price},
            )
            insert_if_missing(
                connection,
                "stock_movements",
                {"batch_id": batch_id, "type": "purchase", "reference_id": purchase_id},
                {"quantity": initial_quantity},
            )
            batch_count += 1

    return {
        "doctors": len(doctor_ids),
        "doctor_schedules": schedule_count,
        "patients": patient_count,
        "lab_tests": len(tests),
        "medicines": len(medicines),
        "medicine_batches": batch_count,
        "suppliers": len(suppliers),
        "purchases": len(purchase_ids),
    }


def run_seed(config: SeedConfig) -> None:
    engine = create_engine(config.database_url, pool_pre_ping=True, hide_parameters=True)
    try:
        with engine.begin() as connection:
            profile_ids = seed_staff_profiles(connection, config.staff)
            counts = seed_catalog(connection, profile_ids["doctor"])
            counts["staff_profiles"] = sum(len(ids) for ids in profile_ids.values())
        print("Seed completed. Existing records were kept; no passwords or patient records were printed.")
        print(", ".join(f"{name}={count}" for name, count in counts.items()))
    finally:
        engine.dispose()


def main() -> int:
    try:
        config = build_config(dict(os.environ))
        run_seed(config)
    except (ValueError, RuntimeError) as error:
        print(f"Seed failed: {error}", file=sys.stderr)
        return 1
    except SQLAlchemyError as error:
        print(f"Seed database operation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
