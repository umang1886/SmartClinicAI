from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import APIError


def next_patient_code(db: Session, year: int) -> str:
    sequence = db.execute(
        text(
            """
            insert into public.counters (key, year, value)
            select 'patient', :year,
                   coalesce(max(split_part(patient_code, '-', 3)::bigint), 0) + 1
            from public.patients
            where patient_code like 'SC-' || cast(:year as text) || '-%'
            on conflict (key, year)
            do update set value = public.counters.value + 1
            returning value
            """
        ),
        {"year": year},
    ).scalar_one()
    if int(sequence) > 99_999:
        raise APIError(409, "PATIENT_ID_EXHAUSTED", "Patient IDs for this year are exhausted.")
    return f"SC-{year}-{int(sequence):05d}"


def next_visit_code(db: Session, year: int) -> str:
    sequence = db.execute(
        text(
            """
            insert into public.counters (key, year, value)
            select 'visit', :year,
                   coalesce(max(split_part(visit_code, '-', 3)::bigint), 0) + 1
            from public.visits
            where visit_code like 'VIS-' || cast(:year as text) || '-%'
            on conflict (key, year)
            do update set value = public.counters.value + 1
            returning value
            """
        ),
        {"year": year},
    ).scalar_one()
    if int(sequence) > 99_999:
        raise APIError(409, "VISIT_ID_EXHAUSTED", "Visit IDs for this year are exhausted.")
    return f"VIS-{year}-{int(sequence):05d}"


def next_visit_token(db: Session, visit_date: date) -> int:
    counter_key = f"visit-token-{visit_date.isoformat()}"
    value = db.execute(
        text(
            """
            insert into public.counters (key, year, value)
            select :key, :year, coalesce(max(token_no), 0) + 1
            from public.visits
            where visit_date = :visit_date
            on conflict (key, year)
            do update set value = public.counters.value + 1
            returning value
            """
        ),
        {"key": counter_key, "year": visit_date.year, "visit_date": visit_date},
    ).scalar_one()
    return int(value)
