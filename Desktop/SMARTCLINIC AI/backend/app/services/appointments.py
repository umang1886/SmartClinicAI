from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import APIError

INDIA_TIME = ZoneInfo("Asia/Kolkata")


def _utc(value: datetime) -> datetime:
    return value.astimezone(ZoneInfo("UTC"))


def _scheduled_slot(
    starts_at: datetime,
    weekday: int,
    schedule_start: time,
    schedule_end: time,
    slot_minutes: int,
) -> bool:
    local_start = starts_at.astimezone(INDIA_TIME)
    local_time = local_start.timetz().replace(tzinfo=None)
    if local_start.weekday() != weekday or local_time < schedule_start or local_time >= schedule_end:
        return False
    if local_start.second or local_start.microsecond:
        return False
    elapsed_seconds = (
        local_time.hour * 3600 + local_time.minute * 60
        - (schedule_start.hour * 3600 + schedule_start.minute * 60 + schedule_start.second)
    )
    return elapsed_seconds >= 0 and elapsed_seconds % (slot_minutes * 60) == 0


def slot_availability(
    db: Session,
    doctor_id: UUID,
    appointment_date: date,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    today = (now or datetime.now(INDIA_TIME)).astimezone(INDIA_TIME).date()
    if appointment_date < today:
        return []

    leave = db.execute(
        text("select 1 from public.doctor_leaves where doctor_id = :doctor_id and date = :date"),
        {"doctor_id": doctor_id, "date": appointment_date},
    ).scalar_one_or_none()
    if leave:
        return []

    schedules = db.execute(
        text(
            """
            select start_time, end_time, slot_minutes, max_patients_per_slot
            from public.doctor_schedules
            where doctor_id = :doctor_id and weekday = :weekday
            order by start_time
            """
        ),
        {"doctor_id": doctor_id, "weekday": appointment_date.weekday()},
    ).mappings().all()
    if not schedules:
        return []

    day_start = datetime.combine(appointment_date, time.min, INDIA_TIME)
    day_end = day_start + timedelta(days=1)
    booked_rows = db.execute(
        text(
            """
            select starts_at, count(*) as booked_count
            from public.appointments
            where doctor_id = :doctor_id
              and starts_at >= :day_start
              and starts_at < :day_end
              and status <> 'cancelled'
            group by starts_at
            """
        ),
        {
            "doctor_id": doctor_id,
            "day_start": _utc(day_start),
            "day_end": _utc(day_end),
        },
    ).mappings().all()
    booked = {
        _utc(row["starts_at"]): int(row.get("booked_count", 1))
        for row in booked_rows
    }
    current_time = now or datetime.now(INDIA_TIME)
    current_time = current_time.astimezone(INDIA_TIME)
    capacities: dict[datetime, int] = {}

    for schedule in schedules:
        start_time = schedule["start_time"]
        end_time = schedule["end_time"]
        duration = int(schedule["slot_minutes"])
        candidate = datetime.combine(appointment_date, start_time, INDIA_TIME)
        end = datetime.combine(appointment_date, end_time, INDIA_TIME)
        while candidate < end:
            if candidate > current_time:
                slot_key = _utc(candidate)
                capacity = int(schedule.get("max_patients_per_slot", 1))
                capacities[slot_key] = min(capacities.get(slot_key, capacity), capacity)
            candidate += timedelta(minutes=duration)

    slots = [
        {
            "starts_at": slot_start,
            "label": slot_start.astimezone(INDIA_TIME).strftime("%I:%M %p"),
            "booked_count": booked.get(slot_start, 0),
            "capacity": capacity,
            "is_available": booked.get(slot_start, 0) < capacity,
        }
        for slot_start, capacity in capacities.items()
    ]
    return sorted(slots, key=lambda slot: slot["starts_at"])


def available_slots(
    db: Session,
    doctor_id: UUID,
    appointment_date: date,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    return [
        slot for slot in slot_availability(db, doctor_id, appointment_date, now=now)
        if slot["is_available"]
    ]


def validate_slot(
    db: Session,
    doctor_id: UUID,
    starts_at: datetime,
    *,
    exclude_appointment_id: UUID | None = None,
    now: datetime | None = None,
) -> datetime:
    local_start = starts_at.astimezone(INDIA_TIME)
    current_time = (now or datetime.now(INDIA_TIME)).astimezone(INDIA_TIME)
    if local_start <= current_time:
        raise APIError(409, "SLOT_UNAVAILABLE", "Choose a future appointment slot.")

    doctor = db.execute(
        text("select id from public.doctors where id = :doctor_id for update"),
        {"doctor_id": doctor_id},
    ).scalar_one_or_none()
    if doctor is None:
        raise APIError(409, "SLOT_UNAVAILABLE", "That doctor is not available for this time.")

    schedules = db.execute(
        text(
            """
            select weekday, start_time, end_time, slot_minutes, max_patients_per_slot
            from public.doctor_schedules
            where doctor_id = :doctor_id and weekday = :weekday
            """
        ),
        {"doctor_id": doctor_id, "weekday": local_start.weekday()},
    ).mappings().all()
    matching_schedules = [
        schedule for schedule in schedules
        if _scheduled_slot(
            local_start,
            int(schedule["weekday"]),
            schedule["start_time"],
            schedule["end_time"],
            int(schedule["slot_minutes"]),
        )
    ]
    if not matching_schedules:
        raise APIError(409, "SLOT_UNAVAILABLE", "That time is not in the doctor's schedule.")

    leave = db.execute(
        text("select 1 from public.doctor_leaves where doctor_id = :doctor_id and date = :date"),
        {"doctor_id": doctor_id, "date": local_start.date()},
    ).scalar_one_or_none()
    if leave:
        raise APIError(409, "SLOT_UNAVAILABLE", "The doctor is unavailable on that date.")

    occupied_query = """
        select count(*) from public.appointments
        where doctor_id = :doctor_id
          and starts_at = :starts_at
          and status <> 'cancelled'
    """
    parameters: dict[str, object] = {
        "doctor_id": doctor_id,
        "starts_at": _utc(local_start),
    }
    if exclude_appointment_id is not None:
        occupied_query += " and id <> :exclude_appointment_id"
        parameters["exclude_appointment_id"] = exclude_appointment_id
    booked_count = int(db.execute(text(occupied_query), parameters).scalar_one())
    capacity = min(int(schedule.get("max_patients_per_slot", 1)) for schedule in matching_schedules)
    if booked_count >= capacity:
        raise APIError(409, "SLOT_FULL", "This slot is full. Choose another available time.")
    return _utc(local_start)


def appointment_conflict(error: Exception) -> bool:
    original = getattr(error, "orig", None)
    diagnostic = getattr(original, "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)
    return constraint_name in {
        "appointments_doctor_slot_active_uq",
        "appointments_doctor_slot_capacity",
    } or (
        original is not None
        and any(
            name in str(original)
            for name in (
                "appointments_doctor_slot_active_uq",
                "appointments_doctor_slot_capacity",
            )
        )
    )
