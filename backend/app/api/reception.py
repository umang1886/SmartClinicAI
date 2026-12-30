from datetime import date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import APIError
from app.core.ids import next_patient_code
from app.core.security import AuthProfile, require_role
from app.schemas.appointments import (
    AppointmentCancel,
    AppointmentReschedule,
    ReceptionAppointment,
    ReceptionAppointmentCreate,
    ReceptionPatient,
    ReceptionPatientCreate,
)
from app.services.appointments import (
    INDIA_TIME,
    appointment_conflict,
    validate_slot,
)
from app.services.notifications import cancel_appointment_notifications, schedule_appointment_notifications

router = APIRouter(prefix="/reception", tags=["reception"])
reception_role = require_role("receptionist")
reception_profile = Annotated[AuthProfile, Depends(reception_role)]
database_session = Annotated[Session, Depends(get_db)]


@router.get(
    "/patients",
    response_model=list[ReceptionPatient],
    dependencies=[Depends(reception_role)],
)
def search_patients(
    db: database_session,
    query: Annotated[str, Query(max_length=120)] = "",
) -> list[ReceptionPatient]:
    normalized_query = query.strip()
    if len(normalized_query) < 2:
        return []
    rows = db.execute(
        text(
            """
            select id, patient_code, full_name, phone, email, dob
            from public.patients
            where patient_code ilike :term
               or phone ilike :term
               or full_name ilike :term
            order by full_name
            limit 50
            """
        ),
        {"term": f"%{normalized_query}%"},
    ).mappings().all()
    return [ReceptionPatient.model_validate(dict(row)) for row in rows]


@router.post("/patients", response_model=ReceptionPatient, status_code=201)
def create_walk_in_patient(
    payload: ReceptionPatientCreate,
    profile: reception_profile,
    db: database_session,
) -> ReceptionPatient:
    code = next_patient_code(db, datetime.now(INDIA_TIME).year)
    try:
        row = db.execute(
            text(
                """
                insert into public.patients (
                    patient_code, full_name, phone, email, dob, gender, consent_whatsapp
                )
                values (:patient_code, :full_name, :phone, :email, :dob, :gender, :consent_whatsapp)
                returning id, patient_code, full_name, phone, email, dob
                """
            ),
            {
                "patient_code": code,
                "full_name": payload.full_name,
                "phone": payload.phone,
                "email": str(payload.email) if payload.email else None,
                "dob": payload.dob,
                "gender": payload.gender,
                "consent_whatsapp": payload.consent_whatsapp,
            },
        ).mappings().one()
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'patient.created_walk_in', 'patient', :patient_id)
                """
            ),
            {"user_id": profile.id, "patient_id": row["id"]},
        )
        db.commit()
        return ReceptionPatient.model_validate(dict(row))
    except IntegrityError as error:
        db.rollback()
        raise APIError(
            409,
            "PATIENT_ALREADY_EXISTS",
            "A patient with this mobile number or Patient ID already exists. Search for the patient instead.",
        ) from error


def _reception_appointment(db: Session, appointment_id: UUID) -> ReceptionAppointment:
    row = db.execute(
        text(
            """
            select a.id, a.patient_id, patient.patient_code,
                   patient.full_name as patient_name, patient.phone as patient_phone,
                   a.doctor_id, doctor_profile.full_name as doctor_name, d.speciality,
                   a.starts_at, a.reason, a.status, a.cancellation_reason
            from public.appointments as a
            join public.patients as patient on patient.id = a.patient_id
            join public.doctors as d on d.id = a.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = d.user_id
            where a.id = :appointment_id
            """
        ),
        {"appointment_id": appointment_id},
    ).mappings().one()
    return ReceptionAppointment.model_validate(dict(row))


def _create_reception_appointment(
    payload: ReceptionAppointmentCreate,
    profile: AuthProfile,
    db: Session,
) -> ReceptionAppointment:
    patient_exists = db.execute(
        text("select 1 from public.patients where id = :patient_id"),
        {"patient_id": payload.patient_id},
    ).scalar_one_or_none()
    if not patient_exists:
        raise APIError(404, "PATIENT_NOT_FOUND", "Search for a registered patient before booking.")
    doctor_exists = db.execute(
        text(
            """
            select 1 from public.doctors as d
            join public.profiles as p on p.id = d.user_id
            where d.id = :doctor_id and p.is_active = true
            """
        ),
        {"doctor_id": payload.doctor_id},
    ).scalar_one_or_none()
    if not doctor_exists:
        raise APIError(404, "DOCTOR_NOT_FOUND", "That doctor is not available.")
    starts_at = validate_slot(db, payload.doctor_id, payload.starts_at)
    appointment_id = db.execute(
        text(
            """
            insert into public.appointments (
                patient_id, doctor_id, starts_at, reason, source
            )
            values (:patient_id, :doctor_id, :starts_at, :reason, 'reception')
            returning id
            """
        ),
        {
            "patient_id": payload.patient_id,
            "doctor_id": payload.doctor_id,
            "starts_at": starts_at,
            "reason": payload.reason,
        },
    ).scalar_one()
    result = _reception_appointment(db, appointment_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'appointment.created', 'appointment', :appointment_id)
            """
        ),
        {"user_id": profile.id, "appointment_id": appointment_id},
    )
    schedule_appointment_notifications(db, appointment_id)
    return result


@router.get(
    "/appointments",
    response_model=list[ReceptionAppointment],
    dependencies=[Depends(reception_role)],
)
def list_reception_appointments(
    db: database_session,
    appointment_date: Annotated[date, Query(alias="date")],
) -> list[ReceptionAppointment]:
    day_start = datetime.combine(appointment_date, time.min, INDIA_TIME)
    day_end = day_start + timedelta(days=1)
    rows = db.execute(
        text(
            """
            select a.id, a.patient_id, patient.patient_code,
                   patient.full_name as patient_name, patient.phone as patient_phone,
                   a.doctor_id, doctor_profile.full_name as doctor_name, d.speciality,
                   a.starts_at, a.reason, a.status, a.cancellation_reason
            from public.appointments as a
            join public.patients as patient on patient.id = a.patient_id
            join public.doctors as d on d.id = a.doctor_id
            join public.profiles as doctor_profile on doctor_profile.id = d.user_id
            where a.starts_at >= :day_start and a.starts_at < :day_end
            order by a.starts_at, patient.full_name
            """
        ),
        {
            "day_start": day_start,
            "day_end": day_end,
        },
    ).mappings().all()
    return [ReceptionAppointment.model_validate(dict(row)) for row in rows]


@router.post("/appointments", response_model=ReceptionAppointment, status_code=201)
def create_reception_appointment(
    payload: ReceptionAppointmentCreate,
    profile: reception_profile,
    db: database_session,
) -> ReceptionAppointment:
    try:
        result = _create_reception_appointment(payload, profile, db)
        db.commit()
        return result
    except IntegrityError as error:
        db.rollback()
        if appointment_conflict(error):
            raise APIError(409, "SLOT_FULL", "This slot is full. Choose another available time.") from error
        raise APIError(409, "APPOINTMENT_CONFLICT", "The appointment could not be saved. Refresh and try again.") from error


@router.post("/appointments/{appointment_id}/reschedule", response_model=ReceptionAppointment)
def reschedule_appointment(
    appointment_id: UUID,
    payload: AppointmentReschedule,
    profile: reception_profile,
    db: database_session,
) -> ReceptionAppointment:
    try:
        cancel_appointment_notifications(db, appointment_id, reminders_only=True)
        current = db.execute(
            text("select status from public.appointments where id = :appointment_id for update"),
            {"appointment_id": appointment_id},
        ).mappings().one_or_none()
        if current is None:
            raise APIError(404, "APPOINTMENT_NOT_FOUND", "Appointment not found.")
        if current["status"] != "confirmed":
            raise APIError(409, "APPOINTMENT_NOT_RESCHEDULABLE", "Only confirmed appointments can be rescheduled.")
        starts_at = validate_slot(
            db,
            payload.doctor_id,
            payload.starts_at,
            exclude_appointment_id=appointment_id,
        )
        updated_id = db.execute(
            text(
                """
                update public.appointments
                set doctor_id = :doctor_id, starts_at = :starts_at
                where id = :appointment_id and status = 'confirmed'
                returning id
                """
            ),
            {
                "doctor_id": payload.doctor_id,
                "starts_at": starts_at,
                "appointment_id": appointment_id,
            },
        ).scalar_one_or_none()
        if updated_id is None:
            raise APIError(409, "APPOINTMENT_NOT_RESCHEDULABLE", "This appointment can no longer be rescheduled.")
        result = _reception_appointment(db, updated_id)
        db.execute(
            text(
                """
                insert into public.audit_logs (user_id, action, entity, entity_id)
                values (:user_id, 'appointment.rescheduled', 'appointment', :appointment_id)
                """
            ),
            {"user_id": profile.id, "appointment_id": appointment_id},
        )
        schedule_appointment_notifications(db, appointment_id)
        db.commit()
        return result
    except IntegrityError as error:
        db.rollback()
        if appointment_conflict(error):
            raise APIError(409, "SLOT_FULL", "This slot is full. Choose another available time.") from error
        raise APIError(409, "APPOINTMENT_CONFLICT", "The appointment could not be rescheduled.") from error
    except APIError:
        db.rollback()
        raise


@router.post("/appointments/{appointment_id}/cancel", response_model=ReceptionAppointment)
def cancel_appointment(
    appointment_id: UUID,
    payload: AppointmentCancel,
    profile: reception_profile,
    db: database_session,
) -> ReceptionAppointment:
    cancel_appointment_notifications(db, appointment_id)
    updated_id = db.execute(
        text(
            """
            update public.appointments
            set status = 'cancelled', cancellation_reason = :reason
            where id = :appointment_id and status = 'confirmed'
            returning id
            """
        ),
        {"appointment_id": appointment_id, "reason": payload.reason},
    ).scalar_one_or_none()
    if updated_id is None:
        db.rollback()
        existing = db.execute(
            text("select status from public.appointments where id = :appointment_id"),
            {"appointment_id": appointment_id},
        ).mappings().one_or_none()
        if existing is None:
            raise APIError(404, "APPOINTMENT_NOT_FOUND", "Appointment not found.")
        raise APIError(409, "APPOINTMENT_NOT_CANCELLABLE", "Only confirmed appointments can be cancelled.")
    result = _reception_appointment(db, updated_id)
    db.execute(
        text(
            """
            insert into public.audit_logs (user_id, action, entity, entity_id)
            values (:user_id, 'appointment.cancelled', 'appointment', :appointment_id)
            """
        ),
        {"user_id": profile.id, "appointment_id": appointment_id},
    )
    db.commit()
    return result
