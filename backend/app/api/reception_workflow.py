from datetime import date, datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.core.ids import next_visit_code, next_visit_token
from app.core.security import AuthProfile, require_role
from app.schemas.reception import (
    ClinicSettings,
    DoctorClinicSetting,
    DoctorFeeUpdate,
    DoctorScheduleSetting,
    DoctorScheduleUpdate,
    LabTestClinicSetting,
    LabTestPriceUpdate,
    QueueEntry,
    ReceptionDashboard,
    SettingsSaved,
    VisitCheckInRequest,
    VisitCheckInResponse,
)
from app.services.appointments import INDIA_TIME, _scheduled_slot
from app.services.notifications import cancel_appointment_notifications

router = APIRouter(prefix="/reception", tags=["reception"])
reception_role = require_role("receptionist")
reception_profile = Annotated[AuthProfile, Depends(reception_role)]
database_session = Annotated[Session, Depends(get_db)]


def _constraint_name(error: IntegrityError) -> str | None:
    original = error.orig
    diagnostic = getattr(original, "diag", None)
    name = getattr(diagnostic, "constraint_name", None)
    if isinstance(name, str):
        return name
    return None


def _visit_response(db: Session, visit_id: UUID) -> VisitCheckInResponse:
    row = db.execute(
        text(
            """
            select v.id, v.visit_code, v.patient_id, patient.patient_code,
                   patient.full_name as patient_name, v.doctor_id,
                   doctor_profile.full_name as doctor_name, v.appointment_id,
                   v.token_no, v.visit_date, v.status
            from public.visits as v
            join public.patients as patient on patient.id = v.patient_id
            join public.doctors as doctor on doctor.id = v.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = doctor.user_id
            where v.id = :visit_id
            """
        ),
        {"visit_id": visit_id},
    ).mappings().one()
    return VisitCheckInResponse.model_validate(dict(row))


def _find_open_visit(db: Session, patient_id: UUID) -> dict[str, Any] | None:
    return db.execute(
        text(
            """
            select visit_code
            from public.visits
            where patient_id = :patient_id
              and status not in ('paid', 'cancelled')
            order by created_at desc
            limit 1
            """
        ),
        {"patient_id": patient_id},
    ).mappings().one_or_none()


@router.post("/visits/check-in", response_model=VisitCheckInResponse, status_code=201)
def check_in_patient(
    payload: VisitCheckInRequest,
    profile: reception_profile,
    db: database_session,
) -> VisitCheckInResponse:
    appointment_id = payload.appointment_id
    if appointment_id is not None:
        cancel_appointment_notifications(db, appointment_id, reminders_only=True)
        appointment = db.execute(
            text(
                """
                select patient_id, doctor_id, starts_at, status
                from public.appointments
                where id = :appointment_id
                for update
                """
            ),
            {"appointment_id": appointment_id},
        ).mappings().one_or_none()
        if appointment is None:
            raise APIError(404, "APPOINTMENT_NOT_FOUND", "Appointment not found.")
        if appointment["status"] != "confirmed":
            raise APIError(409, "APPOINTMENT_NOT_CHECK_IN_READY", "Only confirmed appointments can be checked in.")
        starts_at = appointment["starts_at"]
        if starts_at.astimezone(INDIA_TIME).date() != datetime.now(INDIA_TIME).date():
            raise APIError(409, "APPOINTMENT_NOT_TODAY", "This appointment is not scheduled for today.")
        patient_id = appointment["patient_id"]
        doctor_id = appointment["doctor_id"]
    else:
        patient_id = payload.patient_id
        doctor_id = payload.doctor_id
        if patient_id is None or doctor_id is None:
            raise APIError(422, "WALK_IN_DETAILS_REQUIRED", "Choose a patient and doctor for walk-in check-in.")
        patient_exists = db.execute(
            text("select 1 from public.patients where id = :patient_id"),
            {"patient_id": patient_id},
        ).scalar_one_or_none()
        if not patient_exists:
            raise APIError(404, "PATIENT_NOT_FOUND", "Search for a registered patient before check-in.")

    doctor_exists = db.execute(
        text(
            """
            select 1 from public.doctors as doctor
            join public.profiles as profile on profile.id = doctor.user_id
            where doctor.id = :doctor_id and profile.is_active = true
            """
        ),
        {"doctor_id": doctor_id},
    ).scalar_one_or_none()
    if not doctor_exists:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")

    existing_visit = _find_open_visit(db, patient_id)
    if existing_visit:
        raise APIError(
            409,
            "OPEN_VISIT_EXISTS",
            f"Patient already has an open visit ({existing_visit['visit_code']}).",
        )

    visit_date = datetime.now(INDIA_TIME).date()
    visit_code = next_visit_code(db, visit_date.year)
    token_no = next_visit_token(db, visit_date)
    try:
        visit_id = db.execute(
            text(
                """
                insert into public.visits (
                    visit_code, patient_id, doctor_id, appointment_id, token_no, visit_date
                )
                values (
                    :visit_code, :patient_id, :doctor_id, :appointment_id, :token_no, :visit_date
                )
                returning id
                """
            ),
            {
                "visit_code": visit_code,
                "patient_id": patient_id,
                "doctor_id": doctor_id,
                "appointment_id": appointment_id,
                "token_no": token_no,
                "visit_date": visit_date,
            },
        ).scalar_one()
        if appointment_id is not None:
            updated_appointment = db.execute(
                text(
                    """
                    update public.appointments
                    set status = 'checked_in'
                    where id = :appointment_id and status = 'confirmed'
                    returning id
                    """
                ),
                {"appointment_id": appointment_id},
            ).scalar_one_or_none()
            if updated_appointment is None:
                db.rollback()
                raise APIError(
                    409,
                    "APPOINTMENT_NOT_CHECK_IN_READY",
                    "This appointment can no longer be checked in.",
                )
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'visit.checked_in', 'visit', :visit_id)
                """
            ),
            {"user_id": profile.id, "visit_id": visit_id},
        )
        result = _visit_response(db, visit_id)
        db.commit()
        return result
    except IntegrityError as error:
        db.rollback()
        constraint = _constraint_name(error)
        if constraint == "visits_patient_open_uq":
            raise APIError(
                409,
                "OPEN_VISIT_EXISTS",
                "Patient already has an open visit. Refresh the queue before checking in again.",
            ) from error
        if constraint == "visits_appointment_id_key":
            raise APIError(409, "APPOINTMENT_ALREADY_CHECKED_IN", "This appointment already has a visit.") from error
        raise APIError(409, "VISIT_CONFLICT", "The visit could not be created. Refresh and try again.") from error


@router.get(
    "/queue",
    response_model=list[QueueEntry],
    dependencies=[Depends(reception_role)],
)
def get_live_queue(
    db: database_session,
    queue_date: Annotated[date | None, Query(alias="date")] = None,
) -> list[QueueEntry]:
    visit_date = queue_date or datetime.now(INDIA_TIME).date()
    rows = db.execute(
        text(
            """
            select v.id, v.visit_code, v.token_no, v.visit_date, v.patient_id,
                   patient.patient_code, patient.full_name as patient_name,
                   v.doctor_id, doctor_profile.full_name as doctor_name,
                   v.appointment_id, appointment.starts_at as appointment_time,
                   v.status, v.created_at
            from public.visits as v
            join public.patients as patient on patient.id = v.patient_id
            join public.doctors as doctor on doctor.id = v.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = doctor.user_id
            left join public.appointments as appointment on appointment.id = v.appointment_id
            where v.visit_date = :visit_date
            order by v.token_no
            """
        ),
        {"visit_date": visit_date},
    ).mappings().all()
    return [QueueEntry.model_validate(dict(row)) for row in rows]


@router.get(
    "/dashboard",
    response_model=ReceptionDashboard,
    dependencies=[Depends(reception_role)],
)
def get_reception_dashboard(
    db: database_session,
    dashboard_date: Annotated[date | None, Query(alias="date")] = None,
) -> ReceptionDashboard:
    report_date = dashboard_date or datetime.now(INDIA_TIME).date()
    day_start = datetime.combine(report_date, time.min, INDIA_TIME)
    day_end = day_start + timedelta(days=1)
    row = db.execute(
        text(
            """
            select
                (select count(*) from public.appointments
                 where starts_at >= :day_start and starts_at < :day_end
                   and status <> 'cancelled') as appointments,
                (select count(*) from public.visits
                 where visit_date = :report_date
                   and status not in ('paid', 'cancelled')) as checked_in,
                (select count(*) from public.visits
                 where visit_date = :report_date and status = 'waiting') as waiting,
                (select count(*) from public.invoices as invoice
                 join public.visits as visit on visit.id = invoice.visit_id
                 where visit.visit_date = :report_date and invoice.status = 'unpaid') as pending_bills
            """
        ),
        {
            "day_start": day_start,
            "day_end": day_end,
            "report_date": report_date,
        },
    ).mappings().one()
    return ReceptionDashboard.model_validate({"date": report_date, **dict(row)})


def _clinic_settings(db: Session) -> ClinicSettings:
    doctors = db.execute(
        text(
            """
            select doctor.id, profile.full_name, doctor.speciality,
                   doctor.consultation_fee_paise
            from public.doctors as doctor
            join public.profiles as profile on profile.id = doctor.user_id
            where profile.is_active = true
            order by profile.full_name
            """
        )
    ).mappings().all()
    schedules = db.execute(
        text(
            """
            select schedule.id, schedule.doctor_id, schedule.weekday,
                   schedule.start_time, schedule.end_time, schedule.slot_minutes,
                   schedule.max_patients_per_slot
            from public.doctor_schedules as schedule
            join public.doctors as doctor on doctor.id = schedule.doctor_id
            join public.profiles as profile on profile.id = doctor.user_id
            where profile.is_active = true
            order by schedule.doctor_id, schedule.weekday, schedule.start_time
            """
        )
    ).mappings().all()
    schedules_by_doctor: dict[UUID, list[DoctorScheduleSetting]] = {}
    for schedule in schedules:
        schedules_by_doctor.setdefault(schedule["doctor_id"], []).append(
            DoctorScheduleSetting.model_validate(dict(schedule))
        )
    doctor_settings = [
        DoctorClinicSetting.model_validate(
            {**dict(doctor), "schedules": schedules_by_doctor.get(doctor["id"], [])}
        )
        for doctor in doctors
    ]
    lab_tests = db.execute(
        text(
            """
            select id, name, code, price_paise, is_active
            from public.lab_tests
            order by name
            """
        )
    ).mappings().all()
    return ClinicSettings(
        doctors=doctor_settings,
        lab_tests=[LabTestClinicSetting.model_validate(dict(test)) for test in lab_tests],
    )


@router.get(
    "/settings",
    response_model=ClinicSettings,
    dependencies=[Depends(reception_role)],
)
def get_clinic_settings(db: database_session) -> ClinicSettings:
    return _clinic_settings(db)


@router.post("/settings/doctors/{doctor_id}/fee", response_model=SettingsSaved)
def update_doctor_fee(
    doctor_id: UUID,
    payload: DoctorFeeUpdate,
    profile: reception_profile,
    db: database_session,
) -> SettingsSaved:
    updated = db.execute(
        text(
            """
            update public.doctors
            set consultation_fee_paise = :fee
            where id = :doctor_id
              and exists (
                  select 1 from public.profiles
                  where id = public.doctors.user_id and is_active = true
              )
            returning id
            """
        ),
        {"fee": payload.consultation_fee_paise, "doctor_id": doctor_id},
    ).scalar_one_or_none()
    if updated is None:
        db.rollback()
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'clinic.doctor_fee_updated', 'doctor', :doctor_id)
            """
        ),
        {"user_id": profile.id, "doctor_id": doctor_id},
    )
    db.commit()
    return SettingsSaved()


def _ensure_active_doctor(db: Session, doctor_id: UUID) -> None:
    exists = db.execute(
        text(
            """
            select 1 from public.doctors as doctor
            join public.profiles as profile on profile.id = doctor.user_id
            where doctor.id = :doctor_id and profile.is_active = true
            """
        ),
        {"doctor_id": doctor_id},
    ).scalar_one_or_none()
    if not exists:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")


def _validate_schedule_capacity(db: Session, payload: DoctorScheduleUpdate) -> None:
    db.execute(
        text("select id from public.doctors where id = :doctor_id for update"),
        {"doctor_id": payload.doctor_id},
    ).scalar_one()
    appointments = db.execute(
        text(
            """
            select starts_at
            from public.appointments
            where doctor_id = :doctor_id
              and status <> 'cancelled'
              and starts_at > now()
            order by starts_at
            """
        ),
        {"doctor_id": payload.doctor_id},
    ).mappings().all()
    counts: dict[datetime, int] = {}
    for appointment in appointments:
        starts_at = appointment["starts_at"]
        if _scheduled_slot(
            starts_at,
            payload.weekday,
            payload.start_time,
            payload.end_time,
            payload.slot_minutes,
        ):
            counts[starts_at] = counts.get(starts_at, 0) + 1
    if any(count > payload.max_patients_per_slot for count in counts.values()):
        db.rollback()
        raise APIError(
            409,
            "SCHEDULE_CAPACITY_BELOW_BOOKINGS",
            "The maximum patients per slot cannot be lower than existing appointments.",
        )


@router.post("/settings/schedules", response_model=DoctorScheduleSetting, status_code=201)
def create_doctor_schedule(
    payload: DoctorScheduleUpdate,
    profile: reception_profile,
    db: database_session,
) -> DoctorScheduleSetting:
    _ensure_active_doctor(db, payload.doctor_id)
    try:
        _validate_schedule_capacity(db, payload)
        row = db.execute(
            text(
                """
                insert into public.doctor_schedules (
                    doctor_id, weekday, start_time, end_time, slot_minutes,
                    max_patients_per_slot
                )
                values (
                    :doctor_id, :weekday, :start_time, :end_time, :slot_minutes,
                    :max_patients_per_slot
                )
                returning id, weekday, start_time, end_time, slot_minutes,
                          max_patients_per_slot
                """
            ),
            payload.model_dump(),
        ).mappings().one()
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'clinic.schedule_created', 'doctor_schedule', :schedule_id)
                """
            ),
            {"user_id": profile.id, "schedule_id": row["id"]},
        )
        db.commit()
        return DoctorScheduleSetting.model_validate(dict(row))
    except IntegrityError as error:
        db.rollback()
        raise APIError(409, "SCHEDULE_CONFLICT", "That doctor already has this schedule.") from error


@router.post("/settings/schedules/{schedule_id}", response_model=DoctorScheduleSetting)
def update_doctor_schedule(
    schedule_id: UUID,
    payload: DoctorScheduleUpdate,
    profile: reception_profile,
    db: database_session,
) -> DoctorScheduleSetting:
    _ensure_active_doctor(db, payload.doctor_id)
    try:
        _validate_schedule_capacity(db, payload)
        row = db.execute(
            text(
                """
                update public.doctor_schedules
                set doctor_id = :doctor_id, weekday = :weekday,
                    start_time = :start_time, end_time = :end_time,
                    slot_minutes = :slot_minutes,
                    max_patients_per_slot = :max_patients_per_slot
                where id = :schedule_id
                returning id, weekday, start_time, end_time, slot_minutes,
                          max_patients_per_slot
                """
            ),
            {**payload.model_dump(), "schedule_id": schedule_id},
        ).mappings().one_or_none()
        if row is None:
            db.rollback()
            raise APIError(404, "SCHEDULE_NOT_FOUND", "Doctor schedule not found.")
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'clinic.schedule_updated', 'doctor_schedule', :schedule_id)
                """
            ),
            {"user_id": profile.id, "schedule_id": schedule_id},
        )
        db.commit()
        return DoctorScheduleSetting.model_validate(dict(row))
    except IntegrityError as error:
        db.rollback()
        raise APIError(409, "SCHEDULE_CONFLICT", "That doctor already has this schedule.") from error


@router.post(
    "/settings/lab-tests/{lab_test_id}/price",
    response_model=SettingsSaved,
)
def update_lab_test_price(
    lab_test_id: UUID,
    payload: LabTestPriceUpdate,
    profile: reception_profile,
    db: database_session,
) -> SettingsSaved:
    updated = db.execute(
        text(
            """
            update public.lab_tests
            set price_paise = :price
            where id = :lab_test_id
            returning id
            """
        ),
        {"price": payload.price_paise, "lab_test_id": lab_test_id},
    ).scalar_one_or_none()
    if updated is None:
        db.rollback()
        raise APIError(404, "LAB_TEST_NOT_FOUND", "Lab test not found.")
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'clinic.lab_test_price_updated', 'lab_test', :lab_test_id)
            """
        ),
        {"user_id": profile.id, "lab_test_id": lab_test_id},
    )
    db.commit()
    return SettingsSaved()
